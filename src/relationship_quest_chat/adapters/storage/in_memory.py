"""`ChapterRunRepository`의 in-memory adapter — **직렬형만** 들고 있는다.

살아있는 `ChapterSnapshot`을 캐시하지 않는 것이 이 adapter의 설계 핵심이다. 저장은
`snapshot_to_rows`가 만든 행 dict뿐이고 `load_run`은 매번 `snapshot_from_rows`로 재수화한다.
그래서 도커 없이 도는 기본 스위트가 serde 왕복을 그대로 관통하고, PostgreSQL adapter(태스크 4)는
같은 serde 위에서 SQL·트랜잭션·잠금만 다르게 구현하면 된다.

전이 메서드는 `before`/`after` 스냅샷을 각각 행으로 바꿔 **차분**을 적용한다 — append-only
테이블(대사·assessment·세 이벤트 원장)은 새 키만 덧붙이고, 나머지(aggregate·run 필드·
final_proposal·settlement)는 통째로 갱신한다. PG adapter의 INSERT/UPDATE 문과 같은 모양이다.

원자성: 모든 메서드가 `threading.RLock` 아래에서 **검증을 전부 끝낸 뒤에** 변경을 시작한다
(`_plan_appends` → `_apply`). 예외로 빠져나가는 경로는 저장소를 건드리지 않는다.

시계는 wall clock(`time.time`)이다 — 잡 lease와 backoff가 프로세스 간 의미를 갖는 값이라
`time.monotonic()`을 쓰면 재기동·다중 워커에서 뜻이 달라진다. 테스트 주입은 `clock` 인자로 한다.

**의도적으로 하지 않는 검증**: `carryover_from_run_id`의 존재(PG는 FK가 본다). 그 밖의
계약(소유자 은닉, 열린 run 유일성, 멱등·CAS)은 두 adapter가 동일하게 지켜야 하며
`tests/adapters/storage/test_chapter_run_repository_contract.py`가 그것을 고정한다.
"""

from __future__ import annotations

import json
import math
import time
from collections.abc import Callable, Mapping
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import UTC, datetime
from threading import RLock
from uuid import UUID, uuid4

from relationship_quest_chat.adapters.storage.chapter_serde import (
    RunRows,
    snapshot_from_rows,
    snapshot_to_rows,
    turn_assessment_to_payload,
)
from relationship_quest_chat.domain.chapter.models import ChapterStatus
from relationship_quest_chat.domain.chapter.snapshot import ChapterSnapshot
from relationship_quest_chat.domain.content.aggregates import (
    AggregateVersionRef,
    RunContentBundle,
)
from relationship_quest_chat.domain.generation_result_read import (
    MAX_CANONICAL_RESULT_BYTES,
    generation_result_body,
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
from relationship_quest_chat.ports.chapter_run_repository import (
    MAX_PENDING_ASSESSMENTS,
    PROJECTION_GAP_ALERT_AFTER_SECONDS,
    PROJECTION_GAP_ALERT_INTERVAL_SECONDS,
    AssessmentBacklog,
    AssessmentCapacityExceeded,
    AssessmentGapObservation,
    AssessmentJob,
    AssessmentProjectionOutcome,
    AssessmentProjector,
    AssessmentRecoveryAudit,
    AssessmentRecoveryOutcome,
    AssessmentRecoveryRejected,
    AssessmentRecoveryRequest,
    CanonicalGenerationResult,
    CanonicalReadDeadlineExceeded,
    CanonicalResultsConflict,
    CanonicalResultsTooLarge,
    CanonicalResultsUnavailable,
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
    require_recoverable_run,
    validate_canonical_generation_request,
    validate_generation_fence,
    validate_generation_target,
    validate_lease_seconds,
    validate_run_content_bundle,
    validate_stored_assessment_result,
)
from relationship_quest_chat.ports.content_registry import ContentDefinitionSource

# 한 계보에 하나만 존재할 수 있는 상태(스키마의 `uq_chapter_runs_open` 부분 유니크 인덱스).
OPEN_STATUSES = frozenset({ChapterStatus.ACTIVE.value, ChapterStatus.RESOLVING.value})

JOB_PENDING = "PENDING"
JOB_RUNNING = "RUNNING"
JOB_DONE = "DONE"
JOB_FAILED = "FAILED"

_ACTIVE_GENERATION_STATUSES = frozenset(
    {
        GenerationStatus.PENDING,
        GenerationStatus.GENERATING_TEXT,
        GenerationStatus.TEXT_COMMITTED,
        GenerationStatus.PREPARING_TURN_OUTPUT,
    }
)


def _require_uuid(value: object, field_name: str) -> UUID:
    if not isinstance(value, UUID):
        raise TypeError(f"{field_name} must be a UUID")
    return value


def _dialogue_key(row: dict) -> tuple:
    return (row["turn_no"], row["route"])


def _turn_seq_key(row: dict) -> tuple:
    return (row["turn_no"], row["seq"])


def _seq_key(row: dict) -> tuple:
    return (row["seq"],)


def _turn_key(row: dict) -> tuple:
    # run 하나는 assessor pin 하나만 쓰므로 turn_no가 곧 (turn_no, assessor_version)이다.
    return (row["turn_no"],)


# append-only 테이블과 그 자연키. `RunRows` 필드명 = 테이블명.
_APPEND_TABLES: tuple[tuple[str, Callable[[dict], tuple]], ...] = (
    ("dialogue_turns", _dialogue_key),
    ("turn_assessments", _turn_key),
    ("relationship_events", _turn_seq_key),
    ("topic_events", _turn_seq_key),
    ("objective_events", _seq_key),
)


@dataclass(slots=True)
class _StoredRun:
    """한 run의 저장 표현 전부 — 도메인 객체는 하나도 들고 있지 않다."""

    user_id: str
    character_uid: UUID
    chapter_uid: UUID
    chapter_key: str
    meeting_context: str | None
    voice_id: str | None
    user_display_name: str | None
    background: str | None
    locale: str
    carryover_from_run_id: str | None
    content: RunContentBundle
    assessor_version: str | None
    state_version: int
    dialogue_turns: list[dict]
    turn_assessments: list[dict]
    relationship_events: list[dict]
    topic_events: list[dict]
    objective_events: list[dict]
    aggregate: dict
    final_proposal: dict | None
    settlement: dict | None
    run_fields: dict
    started_at: datetime
    completed_at: datetime | None = None
    client_message_turns: dict[str, int] = field(default_factory=dict)

    @property
    def status(self) -> str:
        return self.run_fields["status"]

    def rows(self) -> RunRows:
        """`snapshot_to_rows`가 내놓는 것과 같은 모양으로 되돌린다.

        `turn_assessments`의 `assessor_version`은 adapter가 채운 컬럼이므로 벗겨낸다 —
        serde가 소유하는 행 모양(`turn_no`/`payload`)과 글자 그대로 같게 유지한다.
        """

        return RunRows(
            dialogue_turns=tuple(self.dialogue_turns),
            turn_assessments=tuple(
                {"turn_no": row["turn_no"], "payload": row["payload"]}
                for row in self.turn_assessments
            ),
            relationship_events=tuple(self.relationship_events),
            topic_events=tuple(self.topic_events),
            objective_events=tuple(self.objective_events),
            aggregate=self.aggregate,
            final_proposal=self.final_proposal,
            settlement=self.settlement,
            run_fields=self.run_fields,
        )


@dataclass(slots=True)
class _Job:
    run_id: str
    turn_no: int
    created_seq: int
    created_at: float
    retry_started_at: float | None = None
    input_fingerprint: str | None = None
    last_failure_kind: str | None = None
    last_failure_retryable: bool | None = None
    status: str = JOB_PENDING
    attempts: int = 0
    claim_version: int = 0
    next_retry_at: float | None = None
    lease_expires_at: float | None = None


@dataclass(frozen=True, slots=True)
class _RawAssessmentResult:
    result: StoredAssessmentResult
    claim_version: int


@dataclass(slots=True)
class _AssessmentProjectionJob:
    run_id: str
    dirty_seq: int
    requested_version: int = 0
    processed_version: int = 0
    next_retry_at: float | None = None
    gap_streak: int = 0
    gap_since: float | None = None
    gap_alerted_at: float | None = None


@dataclass(slots=True)
class _GenerationJob:
    job_id: str
    run_id: str
    turn_no: int
    client_message_id: str
    user_text: str
    created_seq: int
    status: GenerationStatus = GenerationStatus.PENDING
    attempts: int = 0
    lease_expires_at: float | None = None
    committed_turn_no: int | None = None
    committed_segments: tuple[TextSegment, ...] = ()
    tts_client_id: str | None = None
    context_ref: str | None = None
    preset_id: str | None = None
    execution_mode: GenerationExecutionMode = GenerationExecutionMode.WORKER
    last_error_code: str | None = None
    last_error_retryable: bool | None = None
    user_text_fingerprint: str | None = None


def _plan_appends(stored: _StoredRun, before: RunRows, after: RunRows) -> dict[str, list[dict]]:
    """append 차분을 계산하고 전부 검증한다 — 여기서 예외가 나면 저장소는 그대로다."""

    plan: dict[str, list[dict]] = {}
    for name, key_of in _APPEND_TABLES:
        before_keys = {key_of(row) for row in getattr(before, name)}
        after_rows = getattr(after, name)
        after_keys = {key_of(row) for row in after_rows}
        if not before_keys <= after_keys:
            raise ChapterRepositoryError(f"{name} rows disappeared between before and after")
        stored_keys = {key_of(row) for row in getattr(stored, name)}
        added = [row for row in after_rows if key_of(row) not in before_keys]
        for row in added:
            if key_of(row) in stored_keys:
                raise ChapterRepositoryError(f"{name} already has row {key_of(row)}")
        plan[name] = added

    for name in ("final_proposal", "settlement"):
        if getattr(before, name) is not None and getattr(after, name) is None:
            raise ChapterRepositoryError(f"{name} disappeared between before and after")
    return plan


# 쓰기 분할(포트 docstring): 전이 경로가 쓰는 run 필드 ↔ assessment 경로가 쓰는 커서.
_TRANSITION_RUN_FIELDS = ("status", "current_turn_no")
_CURSOR_RUN_FIELD = "assessed_through_turn"


def _apply(stored: _StoredRun, plan: dict[str, list[dict]], after: RunRows) -> None:
    """append 차분과 단발 행만 반영한다.

    aggregate와 run 필드는 **여기서 쓰지 않는다** — 두 경로가 소유 컬럼이 다르므로
    호출자가 자기 몫만 쓴다(`_write_transition_fields` / `_write_cursor_fields`).
    """

    for name, _ in _APPEND_TABLES:
        getattr(stored, name).extend(plan[name])
    if after.final_proposal is not None:
        stored.final_proposal = after.final_proposal
    if after.settlement is not None:
        stored.settlement = after.settlement


def _write_transition_fields(stored: _StoredRun, after: RunRows) -> None:
    """전이 경로의 몫: status·current_turn_no. 커서와 aggregate는 남의 것이다."""

    stored.run_fields = dict(
        stored.run_fields,
        **{name: after.run_fields[name] for name in _TRANSITION_RUN_FIELDS},
    )


def _write_cursor_fields(stored: _StoredRun, after: RunRows) -> None:
    """assessment 경로의 몫: aggregate 행 전체와 run의 assessed_through_turn."""

    stored.aggregate = after.aggregate
    stored.run_fields = dict(
        stored.run_fields, **{_CURSOR_RUN_FIELD: after.run_fields[_CURSOR_RUN_FIELD]}
    )


def _clear_projection_gap(projection: _AssessmentProjectionJob) -> None:
    projection.gap_streak = 0
    projection.gap_since = None
    projection.gap_alerted_at = None


def _clock_datetime(value: float | None) -> datetime | None:
    return None if value is None else datetime.fromtimestamp(value, UTC)


class InMemoryChapterRunRepository:
    """개발·테스트용 `ChapterRunRepository`. 스레드 안전하고 상태는 프로세스 수명뿐이다."""

    def __init__(
        self,
        clock: Callable[[], float] = time.time,
        *,
        content_source: ContentDefinitionSource | None = None,
    ) -> None:
        from relationship_quest_chat.ports.chapter_run_repository import AdmissionPolicy

        self._admission_policy = AdmissionPolicy()
        self._admission_version = 0
        self._admission_audit = []
        self._admission_shadow_rejections = 0
        self._clock = clock
        self._content_source = content_source
        self._lock = RLock()
        self._runs: dict[str, _StoredRun] = {}
        self._session_run_aliases: dict[str, str] = {}
        self._jobs: dict[tuple[str, int], _Job] = {}
        self._job_seq = 0
        self._assessment_recoveries: dict[str, AssessmentRecoveryAudit] = {}
        self._assessment_results: dict[tuple[str, int], _RawAssessmentResult] = {}
        self._assessment_projection_jobs: dict[str, _AssessmentProjectionJob] = {}
        self._assessment_projection_seq = 0
        self._generation_jobs: dict[str, _GenerationJob] = {}
        self._generation_by_client_message: dict[tuple[str, str], str] = {}
        self._generation_events: list[TurnOutputEvent] = []
        self._generation_terminal_events: dict[str, TurnOutputEvent] = {}
        self._generation_event_id = 0
        self._generation_seq = 0

    def bind_content_source(self, source: ContentDefinitionSource) -> None:
        """Supply the rehydration source when the repository was built independently."""

        if self._content_source is None:
            self._content_source = source

    # -- 생성·조회 ---------------------------------------------------------

    def create_session(
        self,
        *,
        user_id: str,
        character_uid: UUID,
        chapter_uid: UUID,
        run_id: str,
        planner: SessionPlanner,
    ) -> PersistedRun:
        with self._lock:
            actual_run_id = self._session_run_aliases.get(run_id, run_id)
            existing = self._runs.get(actual_run_id)
            if existing is not None:
                if existing.user_id != user_id:
                    raise UnknownRun(f"unknown run: {run_id}")
                if existing.character_uid != character_uid or existing.chapter_uid != chapter_uid:
                    raise IdempotencyKeyReused(
                        "Idempotency-Key was used for another chapter session"
                    )
                return self._persisted(actual_run_id, existing)
            plan = planner(self.list_runs(user_id=user_id, character_uid=character_uid))
            if isinstance(plan, PersistedRun):
                if plan.user_id != user_id:
                    raise UnknownRun(f"unknown run: {plan.run_id}")
                if plan.character_uid != character_uid or plan.chapter_uid != chapter_uid:
                    raise IdempotencyKeyReused(
                        "Idempotency-Key was used for another chapter session"
                    )
                # The returned finite run may predate this request key. Bind the
                # response before releasing the owner lock, including after close.
                self._session_run_aliases[run_id] = plan.run_id
                return plan
            previous_runs = {
                previous.run_id: deepcopy(self._runs[previous.run_id])
                for previous, _ in plan.completions
            }
            try:
                for previous, completed in plan.completions:
                    self.record_completion(
                        previous.run_id,
                        expected_state_version=previous.state_version,
                        before=previous.snapshot,
                        after=completed,
                    )
                self.create_run(plan.new_run, initial_snapshot=plan.initial_snapshot)
                return self._persisted(plan.new_run.run_id, self._runs[plan.new_run.run_id])
            except BaseException:
                self._runs.pop(plan.new_run.run_id, None)
                self._runs.update(previous_runs)
                raise

    def create_run(self, new_run: NewRun, *, initial_snapshot: ChapterSnapshot) -> None:
        with self._lock:
            if new_run.run_id in self._runs:
                raise ChapterRepositoryError(f"run already exists: {new_run.run_id}")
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
            # 열린 run 은 **사용자×캐릭터당 하나**다(0004). postgres 의
            # `uq_chapter_runs_open` 과 같은 범위여야 한다.
            for run in self._runs.values():
                if (
                    run.user_id == new_run.user_id
                    and run.character_uid == new_run.character_uid
                    and run.status in OPEN_STATUSES
                ):
                    raise OpenRunExists(
                        "this owner already has an open run for "
                        f"{new_run.character_uid}"
                    )

            rows = snapshot_to_rows(initial_snapshot)
            now = datetime.fromtimestamp(self._clock(), tz=UTC)
            stored_run = _StoredRun(
                user_id=new_run.user_id,
                character_uid=new_run.character_uid,
                chapter_uid=new_run.chapter_uid,
                chapter_key=initial_snapshot.contract.chapter_key,
                meeting_context=new_run.meeting_context,
                voice_id=new_run.voice_id,
                user_display_name=new_run.user_display_name,
                background=new_run.background,
                locale=new_run.locale,
                carryover_from_run_id=new_run.carryover_from_run_id,
                content=new_run.content,
                assessor_version=assessor_version,
                state_version=0,
                dialogue_turns=list(rows.dialogue_turns),
                turn_assessments=[
                    dict(row, assessor_version=assessor_version) for row in rows.turn_assessments
                ],
                relationship_events=list(rows.relationship_events),
                topic_events=list(rows.topic_events),
                objective_events=list(rows.objective_events),
                aggregate=rows.aggregate,
                final_proposal=rows.final_proposal,
                settlement=rows.settlement,
                run_fields=rows.run_fields,
                started_at=now,
                completed_at=(now if rows.run_fields["status"] not in OPEN_STATUSES else None),
            )
            self._runs[new_run.run_id] = stored_run

    def require_run_owner(self, run_id: str, *, user_id: str) -> None:
        with self._lock:
            run = self._runs.get(run_id)
            if run is None or run.user_id != user_id:
                raise UnknownRun(f"unknown run: {run_id}")

    def load_run(self, run_id: str, *, user_id: str | None = None) -> PersistedRun:
        with self._lock:
            run = self._runs.get(run_id)
            # 소유자 불일치는 존재 은닉이다 — 403이 아니라 404.
            if run is None or (user_id is not None and run.user_id != user_id):
                raise UnknownRun(f"unknown run: {run_id}")
            return self._persisted(run_id, run)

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
        with self._lock:
            run = self._runs.get(run_id)
            if run is None or run.user_id != user_id:
                raise UnknownRun(f"unknown run: {run_id}")
            if run.status != "ACTIVE":
                raise RunLocaleSwitchRejected(f"run is not ACTIVE: {run_id}")
            if run.content.ref != expected_ref:
                raise RunLocaleSwitchRejected(f"run content changed: {run_id}")
            if content.ref.release_id != run.content.ref.release_id:
                raise RunLocaleSwitchRejected("locale switch must stay in the pinned release")
            validate_run_content_bundle(
                character_uid=run.character_uid, chapter_uid=run.chapter_uid, content=content
            )
            if any(
                job.run_id == run_id and job.status in _ACTIVE_GENERATION_STATUSES
                for job in self._generation_jobs.values()
            ):
                raise RunLocaleSwitchBusy(f"generation in progress: {run_id}")
            if any(
                key[0] == run_id and job.status != JOB_DONE for key, job in self._jobs.items()
            ):
                raise RunLocaleSwitchBusy(f"assessment in progress: {run_id}")
            if (
                run.assessor_version is not None
                and run.run_fields[_CURSOR_RUN_FIELD] != run.run_fields["current_turn_no"]
            ):
                raise RunLocaleSwitchBusy(f"assessment projection behind: {run_id}")
            run.content = content
            run.locale = locale
            run.voice_id = voice_id
            return self._persisted(run_id, run)

    def list_runs(self, *, user_id: str, character_uid: UUID) -> tuple[PersistedRun, ...]:
        _require_uuid(character_uid, "character_uid")
        with self._lock:
            # 포트 계약: `(started_at, run_id)` 오름차순. dict 삽입 순서에 기대지 않는다.
            return tuple(
                self._persisted(run_id, run)
                for run_id, run in sorted(
                    (
                        (run_id, run)
                        for run_id, run in self._runs.items()
                        if run.user_id == user_id and run.character_uid == character_uid
                    ),
                    key=lambda item: (item[1].started_at, item[0]),
                )
            )

    def find_client_message_turn(self, run_id: str, client_message_id: str) -> int | None:
        with self._lock:
            run = self._runs.get(run_id)
            if run is None:
                # 없는 run에는 그 clientMessageId로 커밋된 턴도 없다(PG의 SELECT와 같은 의미).
                return None
            return run.client_message_turns.get(client_message_id)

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

        with self._lock:
            run = self._require_run(run_id)
            self._check_state_version(run, expected_state_version)
            before_rows = snapshot_to_rows(before)
            after_rows = snapshot_to_rows(after)
            plan = _plan_appends(run, before_rows, after_rows)

            turn_no: int | None = None
            if client_message_id is not None or enqueue_assessment:
                added = plan["dialogue_turns"]
                if len(added) != 1:
                    raise ChapterRepositoryError("commit_turn must add exactly one dialogue turn")
                turn_no = int(added[0]["turn_no"])
            if client_message_id is not None:
                # `uq_dialogue_turns_client_msg` 부분 유니크 인덱스와 같은 의미.
                if client_message_id in run.client_message_turns:
                    raise ChapterRepositoryError(
                        f"client_message_id already used in this run: {client_message_id}"
                    )
            if enqueue_assessment and (run_id, turn_no) in self._jobs:
                raise ChapterRepositoryError(
                    f"assessment job already exists: {run_id} turn {turn_no}"
                )

            _apply(run, plan, after_rows)
            _write_transition_fields(run, after_rows)
            if client_message_id is not None and turn_no is not None:
                run.client_message_turns[client_message_id] = turn_no
            if (
                enqueue_assessment
                and turn_no is not None
                and run.assessor_version is not None
            ):
                self._enqueue(run_id, turn_no)
            run.state_version = expected_state_version + 1
            return run.state_version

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

        with self._lock:
            self._record_assessment_locked(run_id, turn_no=turn_no, before=before, after=after)

    def _record_assessment_locked(
        self,
        run_id: str,
        *,
        turn_no: int,
        before: ChapterSnapshot,
        after: ChapterSnapshot,
    ) -> None:
        run = self._require_run(run_id)
        after_rows = snapshot_to_rows(after)
        payload = _assessment_payload(after_rows, turn_no)
        stored = self._stored_assessment(run, turn_no)
        if stored is not None:
            if stored["payload"] == payload:
                # 워커 재시도. CAS가 이미 지나갔더라도 조용히 no-op이다.
                return
            raise ConflictingAssessment(
                f"turn {turn_no} already has a different assessment for {run.assessor_version}"
            )
        if run.aggregate["assessed_through_turn"] != before.assessed_through_turn:
            raise ConcurrentRunUpdate(
                "assessed_through_turn moved while the assessment was in flight"
            )
        if len(run.turn_assessments) != len(before.assessment_submissions):
            raise ConcurrentRunUpdate("another assessment was stored while this one was in flight")

        before_rows = snapshot_to_rows(before)
        plan = _plan_appends(run, before_rows, after_rows)
        plan["turn_assessments"] = [
            dict(row, assessor_version=run.assessor_version) for row in plan["turn_assessments"]
        ]
        _apply(run, plan, after_rows)
        # status·current_turn_no는 쓰지 않는다 — 그렇지 않으면 proposal 이전 갈래로
        # 반영한 워커가 RESOLVING을 ACTIVE로 되돌린다(포트 docstring의 쓰기 분할).
        _write_cursor_fields(run, after_rows)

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
            run_id, expected_state_version, before, after,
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
        with self._lock:
            if self._require_run(run_id).status != ChapterStatus.ACTIVE.value:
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
        with self._lock:
            key = (run_id, client_message_id)
            existing_id = self._generation_by_client_message.get(key)
            return (
                self._generation_job(self._generation_jobs[existing_id])
                if existing_id is not None
                else None
            )

    def generation_result_for_message(
        self,
        run_id: str,
        client_message_id: str,
        *,
        user_id: str | None = None,
    ) -> GenerationResultSnapshot | None:
        with self._lock:
            run = self._runs.get(run_id)
            if run is None or (user_id is not None and run.user_id != user_id):
                return None
            existing_id = self._generation_by_client_message.get((run_id, client_message_id))
            if existing_id is None:
                return None
            job = self._generation_jobs[existing_id]
            terminal = self._generation_terminal_events.get(existing_id)
            if terminal is not None and terminal.payload.get("attempt") != job.attempts:
                terminal = None
            return GenerationResultSnapshot(self._generation_job(job), terminal)

    def canonical_generation_results(
        self,
        references: tuple[GenerationReference, ...],
        *,
        user_id: str,
        deadline_monotonic: float,
    ) -> tuple[CanonicalGenerationResult, ...]:
        validate_canonical_generation_request(
            references,
            user_id=user_id,
            deadline_monotonic=deadline_monotonic,
        )
        with self._lock:
            if time.monotonic() >= deadline_monotonic:
                raise CanonicalReadDeadlineExceeded("canonical read deadline expired")
            snapshots: list[tuple[GenerationReference, GenerationResultSnapshot]] = []
            unavailable = False
            conflict = False
            for reference in references:
                run = self._runs.get(reference.run_id)
                job_id = self._generation_by_client_message.get(
                    (reference.run_id, reference.client_message_id)
                )
                if run is None or run.user_id != user_id or job_id is None:
                    unavailable = True
                    continue
                job = self._generation_jobs[job_id]
                terminal = self._generation_terminal_events.get(job_id)
                canonical_terminal = terminal is not None and (
                    (job.status is GenerationStatus.READY
                     and terminal.event_type == GenerationEventType.OUTPUT_READY.value)
                    or (job.status is GenerationStatus.FAILED and terminal.event_type == "failed"
                        and job.committed_turn_no is not None)
                )
                if (
                    job.job_id != reference.generation_job_id
                    or job.attempts != reference.attempt
                    or job.execution_mode is not reference.execution_mode
                    or not canonical_terminal
                    or terminal is None
                    or terminal.event_id != reference.terminal_event_id
                    or terminal.payload.get("attempt") != reference.attempt
                ):
                    conflict = True
                    continue
                snapshots.append(
                    (reference, GenerationResultSnapshot(self._generation_job(job), terminal))
                )
            if unavailable:
                raise CanonicalResultsUnavailable("canonical results are unavailable")
            if conflict or len(snapshots) != len(references):
                raise CanonicalResultsConflict("canonical results do not match references")

            results: list[CanonicalGenerationResult] = []
            for reference, snapshot in snapshots:
                body = generation_result_body(snapshot)
                encoded = json.dumps(
                    body, ensure_ascii=False, separators=(",", ":")
                ).encode("utf-8")
                if len(encoded) > MAX_CANONICAL_RESULT_BYTES:
                    raise CanonicalResultsTooLarge("canonical result exceeds 48 KiB")
                results.append(CanonicalGenerationResult(reference, body))
            return tuple(results)

    def confirm_generation_admission(self, receipt: GenerationAdmissionReceipt) -> bool:
        with self._lock:
            started = receipt.started
            if started is None or started.accepted is None:
                return False
            return any(
                event.event_id == started.accepted.event_id
                and event.job_id == started.job.job_id
                and event.event_type == "accepted"
                and event.payload.get("attempt") == started.job.attempts
                for event in self._generation_events
            )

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
        with self._lock:
            run = self._require_run(run_id)
            key = (run_id, client_message_id)
            existing_id = self._generation_by_client_message.get(key)
            if existing_id is not None:
                job = self._generation_jobs[existing_id]
                if not self._generation_job(job).same_message(text=user_text):
                    raise IdempotencyKeyReused("client message id was reused")
                validate_generation_target(target_attempt, self._generation_job(job))
                if target_attempt == job.attempts:
                    return receipt.capture(self._replay_target_locked(job))
                if job.status is GenerationStatus.READY:
                    return receipt.capture(
                        GenerationAttemptStart(
                            self._generation_job(job),
                            GenerationAttemptDisposition.READY_REPLAY,
                            terminal=self._generation_terminal_events[job.job_id],
                        )
                    )
                if job.status is not GenerationStatus.FAILED:
                    raise GenerationInProgress(f"generation already active for run: {run_id}")
                if not job.last_error_retryable:
                    return receipt.capture(
                        GenerationAttemptStart(
                            self._generation_job(job),
                            GenerationAttemptDisposition.FAILED_REPLAY,
                            terminal=self._generation_terminal_events[job.job_id],
                        )
                    )
                if run.status != ChapterStatus.ACTIVE.value:
                    raise TurnSuperseded("generation run is no longer active")
                self._require_assessment_admission_locked(run_id)
                if job.turn_no != int(run.run_fields["current_turn_no"]) + 1:
                    raise TurnSuperseded("generation turn was superseded")
                job.attempts += 1
                job.execution_mode = execution_mode
                job.tts_client_id = tts_client_id
                job.status = (
                    GenerationStatus.PENDING
                    if execution_mode is GenerationExecutionMode.WORKER
                    else GenerationStatus.GENERATING_TEXT
                )
                job.lease_expires_at = (
                    None
                    if execution_mode is GenerationExecutionMode.WORKER
                    else self._clock() + lease_seconds
                )
                job.last_error_code = None
                job.last_error_retryable = None
                if job.user_text == "":
                    # A fingerprint-only fence created this job; the fingerprint
                    # matched above, so the text it never had is this one.
                    job.user_text = user_text
                accepted = self._append_generation_event(
                    job,
                    "accepted",
                    {
                        "status": "GENERATING",
                        "attempt": job.attempts,
                        "executionMode": execution_mode.value,
                    },
                )
                return receipt.capture(
                    GenerationAttemptStart(
                        self._generation_job(job),
                        GenerationAttemptDisposition.STARTED,
                        accepted=accepted,
                    )
                )
            validate_generation_target(target_attempt, None)
            if run.status != ChapterStatus.ACTIVE.value:
                raise TurnSuperseded("generation run is no longer active")
            if any(
                job.run_id == run_id and job.status in _ACTIVE_GENERATION_STATUSES
                for job in self._generation_jobs.values()
            ):
                raise GenerationInProgress(f"generation already active for run: {run_id}")
            self._require_assessment_admission_locked(run_id)
            self._generation_seq += 1
            job = _GenerationJob(
                job_id=f"gen_{uuid4().hex}",
                run_id=run_id,
                turn_no=int(run.run_fields["current_turn_no"]) + 1,
                client_message_id=client_message_id,
                user_text=user_text,
                user_text_fingerprint=generation_user_text_fingerprint(user_text),
                created_seq=self._generation_seq,
                tts_client_id=tts_client_id,
                attempts=1,
                execution_mode=execution_mode,
                status=(
                    GenerationStatus.PENDING
                    if execution_mode is GenerationExecutionMode.WORKER
                    else GenerationStatus.GENERATING_TEXT
                ),
                lease_expires_at=(
                    None
                    if execution_mode is GenerationExecutionMode.WORKER
                    else self._clock() + lease_seconds
                ),
            )
            self._generation_jobs[job.job_id] = job
            self._generation_by_client_message[key] = job.job_id
            accepted = self._append_generation_event(
                job,
                "accepted",
                {
                    "status": "GENERATING",
                    "attempt": 1,
                    "executionMode": execution_mode.value,
                },
            )
            return receipt.capture(
                GenerationAttemptStart(
                    self._generation_job(job),
                    GenerationAttemptDisposition.STARTED,
                    accepted=accepted,
                )
            )

    def opening_generation_job(self, run_id: str) -> GenerationJob | None:
        with self._lock:
            job = self._opening_job_locked(run_id)
            return self._generation_job(job) if job is not None else None

    def generation_jobs_for(self, run_id: str) -> tuple[GenerationJob, ...]:
        """Every generation job stored for this run, oldest first.

        A test-only read: the port has no such query because production code has no
        reason to enumerate a run's jobs. Tests use it to assert that an acceptance
        path created no job at all.
        """

        with self._lock:
            return tuple(
                self._generation_job(job)
                for job in sorted(
                    (job for job in self._generation_jobs.values() if job.run_id == run_id),
                    key=lambda job: job.created_seq,
                )
            )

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
        with self._lock:
            run = self._require_run(run_id)
            key = (run_id, client_message_id)
            existing_id = self._generation_by_client_message.get(key)
            if existing_id is not None:
                existing = self._generation_jobs[existing_id]
                if existing.turn_no != 0:
                    raise IdempotencyKeyReused("client message id was reused")
            opening = self._opening_job_locked(run_id)
            validate_generation_target(
                target_attempt, self._generation_job(opening) if opening is not None else None
            )
            if opening is not None and target_attempt == opening.attempts:
                return receipt.capture(
                    self._speak_on_new_line_locked(
                        opening, self._replay_target_locked(opening), tts_client_id
                    )
                )
            pinned = run.run_fields.get("opening_dialogue")
            if pinned:
                if opening is not None:
                    return receipt.capture(
                        self._existing_pinned_opening(
                            opening,
                            run_active=str(run.run_fields["status"]) == ChapterStatus.ACTIVE.value,
                            execution_mode=execution_mode,
                            tts_client_id=tts_client_id,
                            opening_text=str(pinned),
                        )
                    )
                if str(run.run_fields["status"]) != ChapterStatus.ACTIVE.value:
                    raise OpeningWindowClosed(f"opening window closed for run: {run_id}")
                return receipt.capture(
                    self._synthesize_pinned_opening(
                        run_id,
                        client_message_id,
                        execution_mode=execution_mode,
                        tts_client_id=tts_client_id,
                        opening_text=str(pinned),
                    )
                )
            status = str(run.run_fields["status"])
            current_turn = int(run.run_fields["current_turn_no"])
            if status != ChapterStatus.ACTIVE.value or current_turn > 0:
                raise OpeningWindowClosed(f"opening window closed for run: {run_id}")
            if opening is not None:
                if (
                    opening.status is GenerationStatus.FAILED
                    and opening.last_error_retryable
                    and any(
                        job.run_id == run_id
                        and job.job_id != opening.job_id
                        and job.status in _ACTIVE_GENERATION_STATUSES
                        for job in self._generation_jobs.values()
                    )
                ):
                    raise GenerationInProgress(f"generation already active for run: {run_id}")
                return receipt.capture(
                    self._replay_opening_job(
                        opening, execution_mode, tts_client_id, lease_seconds, retry=True
                    )
                )
            if any(
                job.run_id == run_id and job.status in _ACTIVE_GENERATION_STATUSES
                for job in self._generation_jobs.values()
            ):
                raise GenerationInProgress(f"generation already active for run: {run_id}")
            return receipt.capture(
                self._insert_opening_job(
                    run_id,
                    client_message_id,
                    execution_mode=execution_mode,
                    tts_client_id=tts_client_id,
                    lease_seconds=lease_seconds,
                )
            )

    def _speak_on_new_line_locked(
        self, job: _GenerationJob, started: GenerationAttemptStart, tts_client_id: str | None
    ) -> GenerationAttemptStart:
        """준비된 첫 마디의 재전송이 새 회선으로 왔으면 회선을 갈아 끼우고 READY_SPEAK 로 올린다."""
        if (
            started.disposition is not GenerationAttemptDisposition.READY_REPLAY
            or job.turn_no != 0
            or tts_client_id is None
            or tts_client_id == job.tts_client_id
        ):
            return started
        job.tts_client_id = tts_client_id
        return GenerationAttemptStart(
            self._generation_job(job),
            GenerationAttemptDisposition.READY_SPEAK,
            accepted=started.accepted,
            terminal=started.terminal,
        )

    def _replay_target_locked(self, job: _GenerationJob) -> GenerationAttemptStart:
        """Return this exact attempt, recovering only its already expired lease."""
        if (
            job.status
            in {
                GenerationStatus.GENERATING_TEXT,
                GenerationStatus.TEXT_COMMITTED,
                GenerationStatus.PREPARING_TURN_OUTPUT,
            }
            and job.lease_expires_at is not None
            and job.lease_expires_at <= self._clock()
        ):
            job.status = GenerationStatus.FAILED
            job.lease_expires_at = None
            job.last_error_code = (
                "INLINE_LEASE_EXPIRED"
                if job.execution_mode is GenerationExecutionMode.INLINE
                else "GENERATION_LEASE_EXPIRED"
            )
            job.last_error_retryable = True
            self._generation_terminal_events[job.job_id] = self._append_generation_event(
                job,
                "failed",
                {
                    "errorCode": job.last_error_code,
                    "retryable": True,
                    "attempt": job.attempts,
                },
            )
        if job.status not in {GenerationStatus.READY, GenerationStatus.FAILED}:
            raise GenerationInProgress(f"generation already active for run: {job.run_id}")
        accepted = next(
            (
                event
                for event in reversed(self._generation_events)
                if event.job_id == job.job_id
                and event.event_type == "accepted"
                and event.payload.get("attempt") == job.attempts
            ),
            None,
        )
        return GenerationAttemptStart(
            self._generation_job(job),
            GenerationAttemptDisposition.READY_REPLAY
            if job.status is GenerationStatus.READY
            else GenerationAttemptDisposition.FAILED_REPLAY,
            accepted=accepted,
            terminal=self._generation_terminal_events[job.job_id],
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
        with self._lock:
            job = self._require_generation_job(job_id)
            if job.status is GenerationStatus.READY:
                terminal = self._generation_terminal_events[job_id]
                sentence_events = tuple(
                    event
                    for event in self._generation_events
                    if event.job_id == job_id
                    and event.event_type == GenerationEventType.SENTENCE.value
                    and event.payload.get("attempt") == claim_attempt
                )
                return GenerationTextCommit(self._generation_job(job), sentence_events, terminal)
            self._require_active_generation_claim(job, claim_attempt)
            if job.turn_no != 0:
                raise ChapterRepositoryError("opening commit requires a turn 0 job")
            opening = (after.opening_dialogue or "").strip()
            if not opening:
                raise ChapterRepositoryError("opening commit requires opening dialogue")
            if after.dialogue_turns != before.dialogue_turns:
                raise ChapterRepositoryError("opening commit must not change dialogue")
            run = self._require_run(job.run_id)
            current = run.run_fields.get("opening_dialogue")
            if current is not None and current != after.opening_dialogue:
                raise ChapterRepositoryError("conflicting opening dialogue")
            if current is None:
                self._check_state_version(run, expected_state_version)
                run.run_fields = dict(run.run_fields, opening_dialogue=after.opening_dialogue)
                run.state_version = expected_state_version + 1
                job.status = GenerationStatus.READY
            job.committed_turn_no = 0
            job.committed_segments = segments
            job.lease_expires_at = None
            job.last_error_code = None
            job.last_error_retryable = None
            sentence_events = (
                tuple(
                    self._append_generation_event(
                        job,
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
            terminal = self._append_generation_event(
                job,
                GenerationEventType.OUTPUT_READY.value,
                {
                    "attempt": claim_attempt,
                    "turnNo": 0,
                    "segments": [
                        {"segmentId": item.segment_id, "text": item.text} for item in segments
                    ],
                    "source": OpeningSource(source).value,
                },
            )
            self._generation_terminal_events[job_id] = terminal
            return GenerationTextCommit(self._generation_job(job), sentence_events, terminal)

    def _opening_job_locked(self, run_id: str) -> _GenerationJob | None:
        matches = [
            job
            for job in self._generation_jobs.values()
            if job.run_id == run_id and job.turn_no == 0
        ]
        return matches[0] if matches else None

    def _replay_opening_job(
        self,
        job: _GenerationJob,
        execution_mode: GenerationExecutionMode,
        tts_client_id: str | None,
        lease_seconds: float,
        *,
        retry: bool,
    ) -> GenerationAttemptStart:
        if job.status is GenerationStatus.READY:
            # 준비된 첫 마디를 새 회선이 열었다(다음 통화) — 회선을 갈아 끼우고 발화를 다시
            # 보내게 한다.
            if tts_client_id is not None and tts_client_id != job.tts_client_id:
                job.tts_client_id = tts_client_id
                return GenerationAttemptStart(
                    self._generation_job(job),
                    GenerationAttemptDisposition.READY_SPEAK,
                    terminal=self._generation_terminal_events[job.job_id],
                )
            return GenerationAttemptStart(
                self._generation_job(job),
                GenerationAttemptDisposition.READY_REPLAY,
                terminal=self._generation_terminal_events[job.job_id],
            )
        if job.status is not GenerationStatus.FAILED:
            return GenerationAttemptStart(
                self._generation_job(job),
                GenerationAttemptDisposition.STARTED,
            )
        if not job.last_error_retryable or not retry:
            return GenerationAttemptStart(
                self._generation_job(job),
                GenerationAttemptDisposition.FAILED_REPLAY,
                terminal=self._generation_terminal_events[job.job_id],
            )
        job.attempts += 1
        job.execution_mode = execution_mode
        job.tts_client_id = tts_client_id
        job.status = (
            GenerationStatus.PENDING
            if execution_mode is GenerationExecutionMode.WORKER
            else GenerationStatus.GENERATING_TEXT
        )
        job.lease_expires_at = (
            None
            if execution_mode is GenerationExecutionMode.WORKER
            else self._clock() + lease_seconds
        )
        job.last_error_code = None
        job.last_error_retryable = None
        accepted = self._append_generation_event(
            job,
            "accepted",
            {
                "status": "GENERATING",
                "attempt": job.attempts,
                "executionMode": execution_mode.value,
            },
        )
        return GenerationAttemptStart(
            self._generation_job(job),
            GenerationAttemptDisposition.STARTED,
            accepted=accepted,
        )

    def _insert_opening_job(
        self,
        run_id: str,
        client_message_id: str,
        *,
        execution_mode: GenerationExecutionMode,
        tts_client_id: str | None,
        lease_seconds: float,
    ) -> GenerationAttemptStart:
        existing = self._opening_job_locked(run_id)
        if existing is not None:
            return self._replay_opening_job(
                existing, execution_mode, tts_client_id, lease_seconds, retry=True
            )
        self._generation_seq += 1
        job = _GenerationJob(
            job_id=f"gen_{uuid4().hex}",
            run_id=run_id,
            turn_no=0,
            client_message_id=client_message_id,
            user_text="",
            created_seq=self._generation_seq,
            tts_client_id=tts_client_id,
            attempts=1,
            execution_mode=execution_mode,
            status=(
                GenerationStatus.PENDING
                if execution_mode is GenerationExecutionMode.WORKER
                else GenerationStatus.GENERATING_TEXT
            ),
            lease_expires_at=(
                None
                if execution_mode is GenerationExecutionMode.WORKER
                else self._clock() + lease_seconds
            ),
        )
        self._generation_jobs[job.job_id] = job
        self._generation_by_client_message[(run_id, client_message_id)] = job.job_id
        accepted = self._append_generation_event(
            job,
            "accepted",
            {
                "status": "GENERATING",
                "attempt": 1,
                "executionMode": execution_mode.value,
            },
        )
        return GenerationAttemptStart(
            self._generation_job(job),
            GenerationAttemptDisposition.STARTED,
            accepted=accepted,
        )

    def _existing_pinned_opening(
        self,
        job: _GenerationJob,
        *,
        run_active: bool,
        execution_mode: GenerationExecutionMode,
        tts_client_id: str | None,
        opening_text: str,
    ) -> GenerationAttemptStart:
        """Postgres `_existing_pinned_opening`: a retryable failure commits the text again."""
        if not (job.status is GenerationStatus.FAILED and job.last_error_retryable is True):
            return self._replay_opening_job(job, execution_mode, tts_client_id, 0, retry=False)
        if not run_active:
            raise OpeningWindowClosed(f"opening window closed for run: {job.run_id}")
        segments = character_text_segments(opening_text)
        job.attempts += 1
        job.execution_mode = execution_mode
        job.tts_client_id = tts_client_id
        job.status = GenerationStatus.READY
        job.committed_turn_no = 0
        job.committed_segments = segments
        job.lease_expires_at = None
        job.last_error_code = None
        job.last_error_retryable = None
        terminal = self._append_generation_event(
            job,
            GenerationEventType.OUTPUT_READY.value,
            {
                "attempt": job.attempts,
                "turnNo": 0,
                "executionMode": execution_mode.value,
                "segments": [
                    {"segmentId": item.segment_id, "text": item.text} for item in segments
                ],
                "source": OpeningSource.PINNED.value,
            },
        )
        self._generation_terminal_events[job.job_id] = terminal
        return GenerationAttemptStart(
            self._generation_job(job),
            GenerationAttemptDisposition.READY_SPEAK,
            terminal=terminal,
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
        with self._lock:
            run = self._runs.get(run_id)
            if run is None or run.user_id != user_id:
                return None
            existing_id = self._generation_by_client_message.get((run_id, client_message_id))
            if existing_id is not None:
                job = self._generation_jobs[existing_id]
                public = self._generation_job(job)
                if opening != (job.turn_no == 0) or (
                    not opening
                    and not public.same_message(fingerprint=user_text_fingerprint)
                ):
                    raise IdempotencyKeyReused("client message id was reused")
                if job.attempts >= target_attempt:
                    return self._generation_result_snapshot_locked(job)
                if not (
                    job.status is GenerationStatus.FAILED
                    and job.last_error_retryable is True
                    and target_attempt == job.attempts + 1
                ):
                    raise GenerationInProgress(
                        "generation target attempt does not match current state"
                    )
                if run.status != ChapterStatus.ACTIVE.value:
                    return self._generation_result_snapshot_locked(job)
                job.attempts = target_attempt
                job.status = GenerationStatus.FAILED
                job.execution_mode = GenerationExecutionMode.INLINE
                job.lease_expires_at = None
                job.last_error_code = GENERATION_NOT_ADMITTED
                job.last_error_retryable = True
                self._record_unadmitted_attempt_locked(job)
                return self._generation_result_snapshot_locked(job)
            validate_generation_target(target_attempt, None)
            if run.status != ChapterStatus.ACTIVE.value:
                return None
            if opening and self._opening_job_locked(run_id) is not None:
                raise GenerationInProgress(f"generation already active for run: {run_id}")
            self._generation_seq += 1
            job = _GenerationJob(
                job_id=f"gen_{uuid4().hex}",
                run_id=run_id,
                turn_no=0 if opening else int(run.run_fields["current_turn_no"]) + 1,
                client_message_id=client_message_id,
                user_text="",
                user_text_fingerprint=None if opening else user_text_fingerprint,
                created_seq=self._generation_seq,
                attempts=1,
                execution_mode=GenerationExecutionMode.INLINE,
                status=GenerationStatus.FAILED,
                last_error_code=GENERATION_NOT_ADMITTED,
                last_error_retryable=True,
            )
            self._generation_jobs[job.job_id] = job
            self._generation_by_client_message[(run_id, client_message_id)] = job.job_id
            self._record_unadmitted_attempt_locked(job)
            return self._generation_result_snapshot_locked(job)

    def _record_unadmitted_attempt_locked(self, job: _GenerationJob) -> None:
        self._append_generation_event(
            job,
            "accepted",
            {
                "status": "GENERATING",
                "attempt": job.attempts,
                "executionMode": GenerationExecutionMode.INLINE.value,
            },
        )
        self._generation_terminal_events[job.job_id] = self._append_generation_event(
            job,
            "failed",
            {"errorCode": GENERATION_NOT_ADMITTED, "retryable": True, "attempt": job.attempts},
        )

    def _generation_result_snapshot_locked(self, job: _GenerationJob) -> GenerationResultSnapshot:
        terminal = self._generation_terminal_events.get(job.job_id)
        if terminal is not None and terminal.payload.get("attempt") != job.attempts:
            terminal = None
        return GenerationResultSnapshot(self._generation_job(job), terminal)

    def _synthesize_pinned_opening(
        self,
        run_id: str,
        client_message_id: str,
        *,
        execution_mode: GenerationExecutionMode,
        tts_client_id: str | None,
        opening_text: str,
    ) -> GenerationAttemptStart:
        existing = self._opening_job_locked(run_id)
        if existing is not None:
            return self._existing_pinned_opening(
                existing,
                run_active=True,
                execution_mode=execution_mode,
                tts_client_id=tts_client_id,
                opening_text=opening_text,
            )
        segments = character_text_segments(opening_text)
        self._generation_seq += 1
        job = _GenerationJob(
            job_id=f"gen_{uuid4().hex}",
            run_id=run_id,
            turn_no=0,
            client_message_id=client_message_id,
            user_text="",
            created_seq=self._generation_seq,
            tts_client_id=tts_client_id,
            attempts=1,
            execution_mode=execution_mode,
            status=GenerationStatus.READY,
            committed_turn_no=0,
            committed_segments=segments,
        )
        self._generation_jobs[job.job_id] = job
        self._generation_by_client_message[(run_id, client_message_id)] = job.job_id
        # 저작된 첫 마디는 생성 시도가 없다 — `accepted` 없이 `output_ready` 하나다.
        # 소리는 프레임에 없다: 첫 마디도 다른 턴처럼 voice-svc 발화 발행으로 흘린다.
        terminal = self._append_generation_event(
            job,
            GenerationEventType.OUTPUT_READY.value,
            {
                "attempt": 1,
                "turnNo": 0,
                "executionMode": execution_mode.value,
                "segments": [
                    {"segmentId": item.segment_id, "text": item.text} for item in segments
                ],
                "source": OpeningSource.PINNED.value,
            },
        )
        self._generation_terminal_events[job.job_id] = terminal
        # 지금 커밋한 첫 마디다(재전송이 아니다) — 호출자가 이 표시로 발화를 한 번 보낸다.
        return GenerationAttemptStart(
            self._generation_job(job),
            GenerationAttemptDisposition.READY_SPEAK,
            terminal=terminal,
        )

    def generation_job_for_run(self, run_id: str) -> GenerationJob | None:
        with self._lock:
            jobs = [job for job in self._generation_jobs.values() if job.run_id == run_id]
            if not jobs:
                return None
            return self._generation_job(max(jobs, key=lambda job: job.created_seq))

    def claim_generation_jobs(
        self, *, batch: int, lease_seconds: float
    ) -> tuple[GenerationJob, ...]:
        if batch <= 0:
            return ()
        with self._lock:
            now = self._clock()
            claimed = sorted(
                (
                    job
                    for job in self._generation_jobs.values()
                    if job.execution_mode is GenerationExecutionMode.WORKER
                    and job.status in {GenerationStatus.PENDING, GenerationStatus.TEXT_COMMITTED}
                    and (job.lease_expires_at is None or job.lease_expires_at <= now)
                ),
                key=lambda job: job.created_seq,
            )[:batch]
            for job in claimed:
                job.status = (
                    GenerationStatus.GENERATING_TEXT
                    if job.status is GenerationStatus.PENDING
                    else GenerationStatus.PREPARING_TURN_OUTPUT
                )
                job.lease_expires_at = now + lease_seconds
            return tuple(self._generation_job(job) for job in claimed)

    def renew_generation_lease(
        self, job_id: str, *, claim_attempt: int, lease_seconds: float
    ) -> GenerationJob:
        with self._lock:
            job = self._require_generation_job(job_id)
            self._require_active_generation_claim(job, claim_attempt)
            job.lease_expires_at = self._clock() + lease_seconds
            return self._generation_job(job)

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
        with self._lock:
            job = self._require_generation_job(job_id)
            self._require_active_generation_claim(job, claim_attempt)
            if job.committed_turn_no is not None:
                return self._generation_job(job)
            run = self._require_run(job.run_id)
            if run.state_version != expected_state_version:
                raise ConcurrentRunUpdate("relationship state version changed")
            before_rows, after_rows = snapshot_to_rows(before), snapshot_to_rows(after)
            plan = _plan_appends(run, before_rows, after_rows)
            added = plan["dialogue_turns"]
            if len(added) != 1 or int(added[0]["turn_no"]) != job.turn_no:
                raise ChapterRepositoryError(
                    "generation projection must add its claimed dialogue turn"
                )
            if (
                job.client_message_id in run.client_message_turns
                or (job.run_id, job.turn_no) in self._jobs
            ):
                raise ChapterRepositoryError("generation projection already exists")
            _apply(run, plan, after_rows)
            _write_transition_fields(run, after_rows)
            run.client_message_turns[job.client_message_id] = job.turn_no
            if run.assessor_version is not None:
                self._enqueue(job.run_id, job.turn_no)
            run.state_version = expected_state_version + 1
            job.status = GenerationStatus.TEXT_COMMITTED
            job.committed_turn_no = job.turn_no
            job.committed_segments = segments
            return self._generation_job(job)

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
        with self._lock:
            job = self._require_generation_job(job_id)
            if job.status is GenerationStatus.READY:
                terminal = self._generation_terminal_events[job_id]
                sentence_events = tuple(
                    event
                    for event in self._generation_events
                    if event.job_id == job_id
                    and event.event_type == GenerationEventType.SENTENCE.value
                    and event.payload.get("attempt") == claim_attempt
                )
                return GenerationTextCommit(self._generation_job(job), sentence_events, terminal)
            self._require_active_generation_claim(job, claim_attempt)
            run = self._require_run(job.run_id)
            if run.state_version != expected_state_version:
                raise ConcurrentRunUpdate("relationship state version changed")
            before_rows, after_rows = snapshot_to_rows(before), snapshot_to_rows(after)
            plan = _plan_appends(run, before_rows, after_rows)
            added = plan["dialogue_turns"]
            if len(added) != 1 or int(added[0]["turn_no"]) != job.turn_no:
                raise ChapterRepositoryError("generation commit must append its claimed turn")
            _apply(run, plan, after_rows)
            _write_transition_fields(run, after_rows)
            run.client_message_turns[job.client_message_id] = job.turn_no
            if run.assessor_version is not None:
                self._enqueue(job.run_id, job.turn_no)
            run.state_version += 1
            job.status = GenerationStatus.READY
            job.committed_turn_no = job.turn_no
            job.committed_segments = segments
            job.lease_expires_at = None
            job.last_error_code = None
            job.last_error_retryable = None
            sentence_events = (
                tuple(
                    self._append_generation_event(
                        job,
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
            terminal = self._append_generation_event(
                job,
                GenerationEventType.OUTPUT_READY.value,
                {
                    "attempt": claim_attempt,
                    "turnNo": job.turn_no,
                    "segments": [
                        {"segmentId": item.segment_id, "text": item.text} for item in segments
                    ],
                },
            )
            self._generation_terminal_events[job_id] = terminal
            return GenerationTextCommit(self._generation_job(job), sentence_events, terminal)

    def rebind_opening_line(self, job_id: str, tts_client_id: str) -> None:
        with self._lock:
            job = self._generation_jobs.get(job_id)
            if job is not None and job.turn_no == 0 and job.status is GenerationStatus.READY:
                job.tts_client_id = tts_client_id

    def generation_terminal_event(
        self, job_id: str, *, claim_attempt: int
    ) -> TurnOutputEvent | None:
        with self._lock:
            event = self._generation_terminal_events.get(job_id)
            if event is None:
                job = self._require_generation_job(job_id)
                if job.status is not GenerationStatus.READY or job.attempts != claim_attempt:
                    return None
                event = TurnOutputEvent(
                    event_id=max((item.event_id for item in self._generation_events), default=0),
                    job_id=job.job_id,
                    run_id=job.run_id,
                    turn_no=job.turn_no,
                    event_type=GenerationEventType.OUTPUT_READY.value,
                    payload={
                        "attempt": claim_attempt,
                        "turnNo": job.turn_no,
                        "segments": [
                            {"segmentId": item.segment_id, "text": item.text}
                            for item in job.committed_segments
                        ],
                    },
                )
            if event.payload.get("attempt") != claim_attempt:
                return None
            return event

    def configure_assessment_admission(self, policy, *, actor, reason, expected_version):
        from relationship_quest_chat.ports.chapter_run_repository import validate_audit

        validate_audit(actor, reason)
        with self._lock:
            if expected_version != self._admission_version:
                raise ValueError("admission policy version changed")
            self._admission_policy = policy
            self._admission_version += 1
            self._admission_audit.append((self._admission_version, actor, reason, policy))
            return self._admission_version


    def _assessment_credits_locked(self):
        credits = {}
        for (run_id, turn_no), _job in self._jobs.items():
            run = self._runs[run_id]
            if (
                run.assessor_version is not None
                and run.status != "ABANDONED"
                and turn_no > run.run_fields["assessed_through_turn"]
            ):
                credits[run_id, turn_no] = run.user_id
        for job in self._generation_jobs.values():
            run = self._runs[job.run_id]
            if (
                run.assessor_version is not None
                and run.status != "ABANDONED"
                and job.turn_no > run.run_fields["assessed_through_turn"]
                and job.status in _ACTIVE_GENERATION_STATUSES
            ):
                credits[job.run_id, job.turn_no] = run.user_id
        return credits


    def assessment_admission_snapshot(self):
        with self._lock:
            credits = self._assessment_credits_locked()
            return {
                "outstanding": len(credits),
                "mode": self._admission_policy.mode,
                "version": self._admission_version,
                "shadowRejected": self._admission_shadow_rejections,
            }


    def assessment_admission_replaces_legacy(self, run_id):
        with self._lock:
            return self._admission_policy.replaces_legacy(self._require_run(run_id).user_id)


    def _require_assessment_admission_locked(self, run_id):
        run = self._require_run(run_id)
        if run.assessor_version is None:
            return
        policy = self._admission_policy
        if (
            not policy.replaces_legacy(run.user_id)
            and self.pending_assessment_count(run_id) >= MAX_PENDING_ASSESSMENTS
        ):
            raise AssessmentBacklog("assessment backlog is full")
        credits = self._assessment_credits_locked()
        rejected = (
            len(credits) >= policy.global_limit
            or sum(member == run.user_id for member in credits.values()) >= policy.member_limit
        )
        if rejected and policy.mode == "enforce":
            raise AssessmentCapacityExceeded("assessment capacity is full")
        if rejected and policy.mode == "shadow":
            self._admission_shadow_rejections += 1

    def pending_assessment_count(self, run_id: str) -> int:
        with self._lock:
            run = self._runs.get(run_id)
            if run is None:
                return 0
            assessed_through_turn = int(run.run_fields["assessed_through_turn"])
            return sum(
                1
                for job in self._jobs.values()
                if job.run_id == run_id and job.turn_no > assessed_through_turn
            )

    def fail_generation(
        self,
        job_id: str,
        *,
        error_code: str,
        retryable: bool,
        message: str,
        claim_attempt: int,
    ) -> TurnOutputEvent:
        with self._lock:
            job = self._require_generation_job(job_id)
            if job.status is GenerationStatus.READY:
                return self._generation_terminal_events[job_id]
            if job.status is GenerationStatus.FAILED:
                return self._generation_terminal_events[job_id]
            self._require_active_generation_claim(job, claim_attempt)
            job.status = GenerationStatus.FAILED
            job.lease_expires_at = None
            job.last_error_code = error_code
            job.last_error_retryable = retryable
            event = self._append_generation_event(
                job,
                "failed",
                {"errorCode": error_code, "retryable": retryable, "attempt": claim_attempt},
            )
            self._generation_terminal_events[job_id] = event
            return event

    def append_generation_event(
        self,
        job_id: str,
        event_type: str,
        payload: Mapping[str, object],
        *,
        claim_attempt: int,
    ) -> TurnOutputEvent:
        with self._lock:
            job = self._require_generation_job(job_id)
            self._require_active_generation_claim(job, claim_attempt)
            return self._append_generation_event(
                job, event_type, {"attempt": claim_attempt, **dict(payload)}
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
        active = {
            GenerationStatus.GENERATING_TEXT,
            GenerationStatus.TEXT_COMMITTED,
            GenerationStatus.PREPARING_TURN_OUTPUT,
        }
        with self._lock:
            now = self._clock()
            candidates = sorted(
                (
                    job
                    for job in self._generation_jobs.values()
                    if (run_id is None or job.run_id == run_id)
                    and (not inline_only or job.execution_mode is GenerationExecutionMode.INLINE)
                    and job.status in active
                    and job.lease_expires_at is not None
                    and job.lease_expires_at <= now
                ),
                key=lambda job: (job.lease_expires_at, job.job_id),
            )[:batch]
            claims = tuple((job.job_id, job.attempts) for job in candidates)
        recovered = 0
        for job_id, attempt in claims:
            # Match the PostgreSQL adapter's one-job transaction boundary. A new
            # attempt/renewal between candidate scan and lock must remain untouched.
            with self._lock:
                job = self._require_generation_job(job_id)
                if (
                    job.attempts != attempt
                    or job.status not in active
                    or job.lease_expires_at is None
                    or job.lease_expires_at > self._clock()
                ):
                    continue
                job.status = GenerationStatus.FAILED
                job.lease_expires_at = None
                job.last_error_code = (
                    "INLINE_LEASE_EXPIRED"
                    if job.execution_mode is GenerationExecutionMode.INLINE
                    else "GENERATION_LEASE_EXPIRED"
                )
                job.last_error_retryable = True
                event = self._append_generation_event(
                    job,
                    "failed",
                    {"errorCode": job.last_error_code, "retryable": True, "attempt": attempt},
                )
                self._generation_terminal_events[job.job_id] = event
                recovered += 1
        return recovered

    def generation_events_after(
        self, run_id: str, *, after_event_id: int
    ) -> tuple[TurnOutputEvent, ...]:
        with self._lock:
            return tuple(
                event
                for event in self._generation_events
                if event.run_id == run_id
                and event.event_id > after_event_id
                and (
                    event.payload.get("attempt") is None
                    or event.payload.get("attempt") == self._generation_jobs[event.job_id].attempts
                )
            )

    def publish_assessment_ready(
        self, run_id: str, *, turn_no: int, payload: Mapping[str, object]
    ) -> TurnOutputEvent | None:
        with self._lock:
            if any(
                item.run_id == run_id
                and item.turn_no == turn_no
                and item.event_type == "assessment_ready"
                for item in self._generation_events
            ):
                return None
            job = next(
                (
                    item
                    for item in self._generation_jobs.values()
                    if item.run_id == run_id and item.turn_no == turn_no
                ),
                None,
            )
            if job is None:
                return None
            return self._append_generation_event(job, "assessment_ready", dict(payload))

    def publish_assessment_run_event(self, run_id: str, *, turn_no: int) -> None:
        """The cross-service run-events feed is available only in PostgreSQL."""

    def _generation_job(self, job: _GenerationJob) -> GenerationJob:
        return GenerationJob(
            job_id=job.job_id,
            run_id=job.run_id,
            turn_no=job.turn_no,
            client_message_id=job.client_message_id,
            user_text=job.user_text,
            status=job.status,
            attempts=job.attempts,
            tts_client_id=job.tts_client_id,
            committed_turn_no=job.committed_turn_no,
            committed_segments=job.committed_segments,
            execution_mode=job.execution_mode,
            last_error_code=job.last_error_code,
            last_error_retryable=job.last_error_retryable,
            lease_expires_at=job.lease_expires_at,
            user_text_fingerprint=job.user_text_fingerprint,
        )

    def _append_generation_event(
        self, job: _GenerationJob, event_type: str, payload: Mapping[str, object]
    ) -> TurnOutputEvent:
        self._generation_event_id += 1
        event = TurnOutputEvent(
            event_id=self._generation_event_id,
            job_id=job.job_id,
            run_id=job.run_id,
            turn_no=job.turn_no,
            event_type=event_type,
            payload=payload,
            created_at=self._clock(),
        )
        self._generation_events.append(event)
        return event

    def _require_generation_job(self, job_id: str) -> _GenerationJob:
        try:
            return self._generation_jobs[job_id]
        except KeyError as error:
            raise ChapterRepositoryError(f"unknown generation job: {job_id}") from error

    def _require_active_generation_claim(self, job: _GenerationJob, claim_attempt: int) -> None:
        if (
            job.status
            not in {
                GenerationStatus.GENERATING_TEXT,
                GenerationStatus.TEXT_COMMITTED,
                GenerationStatus.PREPARING_TURN_OUTPUT,
            }
            or job.lease_expires_at is None
            or job.lease_expires_at <= self._clock()
            or job.attempts != claim_attempt
        ):
            raise StaleGenerationClaim(f"stale generation claim: {job.job_id}")

    # -- assessment jobs (outbox) -----------------------------------------

    def claim_assessment_jobs(
        self, *, batch: int, lease_seconds: float
    ) -> tuple[AssessmentJob, ...]:
        """PENDING이고 backoff가 끝난 잡을 RESOLVING run 우선 + created FIFO로 집는다."""

        if batch <= 0:
            return ()
        with self._lock:
            now = self._clock()
            ready = [
                job
                for job in self._jobs.values()
                if job.status == JOB_PENDING
                and self._runs[job.run_id].status != ChapterStatus.ABANDONED.value
                and (job.next_retry_at is None or job.next_retry_at <= now)
            ]
            # final barrier가 기다리는 run이 먼저다. 상태는 집는 시점에 다시 읽는다.
            ready.sort(
                key=lambda job: (0 if self._is_resolving(job.run_id) else 1, job.created_seq)
            )
            claimed = ready[:batch]
            for job in claimed:
                job.status = JOB_RUNNING
                if job.retry_started_at is None:
                    job.retry_started_at = now
                job.claim_version += 1
                job.lease_expires_at = now + lease_seconds
            return tuple(
                AssessmentJob(
                    run_id=job.run_id,
                    turn_no=job.turn_no,
                    attempts=job.attempts,
                    claim_version=job.claim_version,
                    queue_age_seconds=now - job.created_at,
                    retry_elapsed_seconds=now - job.retry_started_at,
                    last_failure_kind=job.last_failure_kind,
                )
                for job in claimed
            )

    def pin_claimed_assessment_input(
        self, run_id: str, turn_no: int, *, claim_version: int, input_fingerprint: str,
    ) -> None:
        if len(input_fingerprint) != 64 or any(
            c not in "0123456789abcdef" for c in input_fingerprint
        ):
            raise ChapterRepositoryError("invalid assessment input fingerprint")
        with self._lock:
            job = self._require_job(run_id, turn_no)
            self._require_active_assessment_claim(job, claim_version)
            if job.input_fingerprint is not None and job.input_fingerprint != input_fingerprint:
                raise ConflictingAssessment("assessment input fingerprint changed")
            job.input_fingerprint = input_fingerprint

    def renew_assessment_lease(
        self,
        run_id: str,
        turn_no: int,
        *,
        claim_version: int,
        lease_seconds: float,
    ) -> bool:
        duration = validate_lease_seconds(lease_seconds)
        with self._lock:
            now = self._clock()
            job = self._jobs.get((run_id, turn_no))
            if (
                job is None
                or job.status != JOB_RUNNING
                or job.claim_version != claim_version
                or job.lease_expires_at is None
                or job.lease_expires_at <= now
            ):
                return False
            job.lease_expires_at = max(job.lease_expires_at, now + duration)
            return True

    def _require_active_assessment_claim(self, job: _Job, claim_version: int) -> None:
        if (
            job.status != JOB_RUNNING
            or job.claim_version != claim_version
            or job.lease_expires_at is None
            or job.lease_expires_at <= self._clock()
        ):
            raise StaleAssessmentClaim(f"stale assessment claim: {job.run_id} turn {job.turn_no}")

    def record_claimed_assessment(
        self,
        run_id: str,
        *,
        turn_no: int,
        before: ChapterSnapshot,
        after: ChapterSnapshot,
        claim_version: int,
    ) -> None:
        with self._lock:
            job = self._require_job(run_id, turn_no)
            self._require_active_assessment_claim(job, claim_version)
            self._record_assessment_locked(run_id, turn_no=turn_no, before=before, after=after)
            job.status = JOB_DONE
            job.lease_expires_at = None
            job.next_retry_at = None

    def store_claimed_assessment_result(
        self,
        run_id: str,
        *,
        result: StoredAssessmentResult,
        claim_version: int,
    ) -> bool:
        """Persist raw inference, finish its fenced job and dirty projection atomically."""

        with self._lock:
            run = self._require_run(run_id)
            persisted = self._persisted(run_id, run)
            validate_stored_assessment_result(persisted, result)
            key = (run_id, result.turn_no)
            existing = self._assessment_results.get(key)
            if existing is not None:
                if existing.claim_version != claim_version:
                    raise StaleAssessmentClaim(
                        f"stale assessment claim: {run_id} turn {result.turn_no}"
                    )
                if existing.result != result:
                    raise ConflictingAssessment(
                        f"turn {result.turn_no} already has a different raw assessment result"
                    )
                return False

            job = self._require_job(run_id, result.turn_no)
            self._require_active_assessment_claim(job, claim_version)
            canonical = self._stored_assessment(run, result.turn_no)
            if canonical is not None and canonical["payload"] != turn_assessment_to_payload(
                result.assessment
            ):
                raise ConflictingAssessment(
                    f"turn {result.turn_no} already has a different projected assessment"
                )

            projection = self._assessment_projection_jobs.get(run_id)
            if projection is None:
                self._assessment_projection_seq += 1
                projection = _AssessmentProjectionJob(
                    run_id=run_id,
                    dirty_seq=self._assessment_projection_seq,
                )
            elif projection.requested_version == projection.processed_version:
                self._assessment_projection_seq += 1
                projection.dirty_seq = self._assessment_projection_seq

            self._assessment_results[key] = _RawAssessmentResult(
                result=result,
                claim_version=claim_version,
            )
            job.status = JOB_DONE
            job.lease_expires_at = None
            job.next_retry_at = None
            projection.requested_version += 1
            projection.next_retry_at = None
            self._assessment_projection_jobs[run_id] = projection
            return True

    def pending_assessment_projection_runs(self, *, batch: int) -> tuple[str, ...]:
        if batch <= 0:
            return ()
        with self._lock:
            now = self._clock()
            due = [
                job
                for job in self._assessment_projection_jobs.values()
                if job.requested_version > job.processed_version
                and (job.next_retry_at is None or job.next_retry_at <= now)
            ]
            due.sort(key=lambda job: (job.dirty_seq, job.run_id))
            return tuple(job.run_id for job in due[:batch])

    def project_assessment_results(
        self,
        run_id: str,
        *,
        projector: AssessmentProjector,
        retry_delay_seconds: float = 1.0,
        gap_backoff: bool = False,
    ) -> AssessmentProjectionOutcome | None:
        delay = float(retry_delay_seconds)
        if delay <= 0.0 or not math.isfinite(delay):
            raise ValueError("retry_delay_seconds must be a positive finite number")

        with self._lock:
            projection = self._assessment_projection_jobs.get(run_id)
            now = self._clock()
            if (
                projection is None
                or projection.requested_version == projection.processed_version
                or (projection.next_retry_at is not None and projection.next_retry_at > now)
            ):
                return None

            try:
                run = self._require_run(run_id)
                persisted = self._persisted(run_id, run)
                before = persisted.snapshot
                requested_version = projection.requested_version
                if before.status is ChapterStatus.ABANDONED:
                    # Explicit abandonment cancels state application, including a
                    # result committed by a provider call already in flight. Keep
                    # the immutable result for audit and retire only its dirty work.
                    projection.processed_version = requested_version
                    projection.next_retry_at = None
                    _clear_projection_gap(projection)
                    return AssessmentProjectionOutcome(
                        run_id=run_id,
                        assessed_through_turn=before.assessed_through_turn,
                        projected_turns=0,
                        pending_gap=False,
                    )
                results = tuple(
                    raw.result
                    for (candidate_run_id, turn_no), raw in sorted(
                        self._assessment_results.items(), key=lambda item: item[0][1]
                    )
                    if candidate_run_id == run_id
                    and turn_no > before.assessed_through_turn
                )
                after = projector(persisted, results)
                self._validate_projection(before, after, results)
                before_rows = snapshot_to_rows(before)
                after_rows = snapshot_to_rows(after)
                plan = _plan_appends(run, before_rows, after_rows)
            except Exception:
                projection.next_retry_at = max(
                    projection.next_retry_at or 0.0,
                    self._clock() + delay,
                )
                raise

            projected_turns = after.assessed_through_turn - before.assessed_through_turn
            remaining = any(
                candidate_run_id == run_id and turn_no > after.assessed_through_turn
                for candidate_run_id, turn_no in self._assessment_results
            )

            _apply(run, plan, after_rows)
            _write_cursor_fields(run, after_rows)
            gap_alert = False
            if remaining:
                now = self._clock()
                if gap_backoff:
                    delay = max(delay, projection_gap_delay_seconds(projection.gap_streak))
                    gap_alert = (
                        projection.gap_since is not None
                        and projection.gap_since <= now - PROJECTION_GAP_ALERT_AFTER_SECONDS
                        and (
                            projection.gap_alerted_at is None
                            or projection.gap_alerted_at
                            <= now - PROJECTION_GAP_ALERT_INTERVAL_SECONDS
                        )
                    )
                    if gap_alert:
                        projection.gap_alerted_at = now
                projection.gap_streak += 1
                if projection.gap_since is None:
                    projection.gap_since = now
                projection.next_retry_at = now + delay
            else:
                projection.processed_version = requested_version
                projection.next_retry_at = None
                _clear_projection_gap(projection)
            return AssessmentProjectionOutcome(
                run_id=run_id,
                assessed_through_turn=after.assessed_through_turn,
                projected_turns=projected_turns,
                pending_gap=remaining,
                gap_streak=projection.gap_streak,
                gap_seconds=(
                    None
                    if projection.gap_since is None
                    else max(0.0, self._clock() - projection.gap_since)
                ),
                gap_alert=gap_alert,
            )

    def read_assessment_gap(self, run_id: str, *, missing_turn: int) -> AssessmentGapObservation:
        with self._lock:
            projection = self._assessment_projection_jobs.get(run_id)
            job = self._jobs.get((run_id, int(missing_turn)))
            return AssessmentGapObservation(
                gap_since=_clock_datetime(
                    None if projection is None else projection.gap_since
                ),
                missing_job_status=None if job is None else job.status,
                missing_job_retry_started_at=_clock_datetime(
                    None if job is None else job.retry_started_at
                ),
                observed_at=datetime.fromtimestamp(self._clock(), UTC),
            )

    @staticmethod
    def _validate_projection(
        before: ChapterSnapshot,
        after: ChapterSnapshot,
        results: tuple[StoredAssessmentResult, ...],
    ) -> None:
        if after.run_id != before.run_id:
            raise ChapterRepositoryError("assessment projection belongs to another run")
        if after.dialogue_turns != before.dialogue_turns:
            raise ChapterRepositoryError("assessment projection changed dialogue turns")
        if (
            after.status != before.status
            or after.final_proposal != before.final_proposal
            or after.settlement != before.settlement
        ):
            raise ChapterRepositoryError("assessment projection changed transition state")
        if after.assessed_through_turn < before.assessed_through_turn:
            raise ChapterRepositoryError("assessment projection moved the cursor backwards")

        before_by_turn = {
            submission.turn_no: submission.assessment
            for submission in before.assessment_submissions
        }
        after_by_turn = {
            submission.turn_no: submission.assessment
            for submission in after.assessment_submissions
        }
        if any(
            after_by_turn.get(turn_no) != assessment
            for turn_no, assessment in before_by_turn.items()
        ):
            raise ChapterRepositoryError("assessment projection changed stored assessments")
        by_turn = {result.turn_no: result for result in results}
        expected_turns = range(
            before.assessed_through_turn + 1,
            after.assessed_through_turn + 1,
        )
        for expected_turn in expected_turns:
            raw = by_turn.get(expected_turn)
            expected = raw.assessment if raw is not None else before_by_turn.get(expected_turn)
            if expected is None or after_by_turn.get(expected_turn) != expected:
                raise ChapterRepositoryError("assessment projection does not match raw results")
        for turn_no, assessment in after_by_turn.items():
            if turn_no in before_by_turn:
                continue
            raw = by_turn.get(turn_no)
            if raw is None or raw.assessment != assessment:
                raise ChapterRepositoryError(
                    "assessment projection added a result without raw data"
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

        with self._lock:
            job = self._require_job(run_id, turn_no)
            self._require_active_assessment_claim(job, claim_version)
            job.attempts += 1
            job.last_failure_kind = failure_kind
            job.last_failure_retryable = failure_retryable
            job.lease_expires_at = None
            if retry_delay_seconds is None:
                job.status = JOB_FAILED
                job.next_retry_at = None
                return
            job.status = JOB_PENDING
            job.next_retry_at = self._clock() + retry_delay_seconds

    def recover_assessment(
        self, request: AssessmentRecoveryRequest, *, input_fingerprint: str,
    ) -> AssessmentRecoveryOutcome:
        with self._lock:
            existing = self._assessment_recoveries.get(request.recovery_id)
            if existing is not None:
                if existing.request != request or existing.input_fingerprint != input_fingerprint:
                    raise AssessmentRecoveryRejected("recovery id already has a different request")
                return existing.outcome
            run = self._require_run(request.run_id)
            persisted = self._persisted(request.run_id, run)
            require_recoverable_run(persisted, request)
            job = self._require_job(request.run_id, request.turn_no)
            if job.claim_version != request.expected_claim_version or job.status == JOB_RUNNING:
                raise AssessmentRecoveryRejected("attempt changed or is still running")
            if job.input_fingerprint is not None and job.input_fingerprint != input_fingerprint:
                raise AssessmentRecoveryRejected("original input fingerprint differs")
            raw = self._assessment_results.get((request.run_id, request.turn_no))
            if raw is not None:
                validate_stored_assessment_result(persisted, raw.result)
                if raw.result.input_fingerprint != input_fingerprint:
                    raise AssessmentRecoveryRejected("saved result input fingerprint differs")
                action = "PROJECT_SAVED_RESULT"
                projection = self._assessment_projection_jobs.get(request.run_id)
                if projection is None:
                    self._assessment_projection_seq += 1
                    projection = _AssessmentProjectionJob(
                        request.run_id, dirty_seq=self._assessment_projection_seq,
                    )
                    self._assessment_projection_jobs[request.run_id] = projection
                projection.requested_version += 1
                projection.next_retry_at = None
                job.status = JOB_DONE
            else:
                if job.status != JOB_FAILED:
                    raise AssessmentRecoveryRejected("inference is not failed")
                action = "REQUEUE_INFERENCE"
            audit = AssessmentRecoveryAudit(
                request, action, input_fingerprint, job.attempts, job.last_failure_kind,
            )
            if raw is None:
                job.status = JOB_PENDING
                job.attempts = 0
                job.retry_started_at = None
                job.input_fingerprint = input_fingerprint
                job.claim_version += 1
            job.lease_expires_at = None
            job.next_retry_at = None
            self._assessment_recoveries[request.recovery_id] = audit
            return audit.outcome

    def assessment_recovery_history(self, run_id: str,
                                    turn_no: int) -> tuple[AssessmentRecoveryAudit, ...]:
        with self._lock:
            return tuple(audit for audit in self._assessment_recoveries.values()
                         if audit.request.run_id == run_id and audit.request.turn_no == turn_no)

    def recover_expired_leases(self) -> int:
        with self._lock:
            now = self._clock()
            recovered = 0
            for job in self._jobs.values():
                if (
                    job.status == JOB_RUNNING
                    and job.lease_expires_at is not None
                    and job.lease_expires_at <= now
                ):
                    job.status = JOB_PENDING
                    job.lease_expires_at = None
                    recovered += 1
            return recovered

    def pending_assessment_stats(self) -> tuple[int, int, float | None]:
        """(PENDING 건수, FAILED 건수, 가장 오래 기다린 PENDING 잡의 대기 초)."""

        with self._lock:
            now = self._clock()
            live = [job for job in self._jobs.values()
                    if self._runs[job.run_id].status != ChapterStatus.ABANDONED.value]
            waits = [now - job.created_at for job in live if job.status == JOB_PENDING]
            failed = sum(1 for job in live if job.status == JOB_FAILED)
            if not waits:
                return (0, failed, None)
            return (len(waits), failed, max(waits))

    # -- 내부 -------------------------------------------------------------

    def _persisted(self, run_id: str, run: _StoredRun) -> PersistedRun:
        return PersistedRun(
            run_id=run_id,
            user_id=run.user_id,
            character_uid=run.character_uid,
            chapter_uid=run.chapter_uid,
            meeting_context=run.meeting_context,
            voice_id=run.voice_id,
            user_display_name=run.user_display_name,
            background=run.background,
            locale=run.locale,
            carryover_from_run_id=run.carryover_from_run_id,
            state_version=run.state_version,
            assessor_version=run.assessor_version,
            content=run.content,
            started_at=run.started_at,
            completed_at=run.completed_at,
            # 살아있는 스냅샷 캐시가 없다 — 매번 저장된 행에서 재수화한다.
            snapshot=snapshot_from_rows(
                run_id=run_id,
                chapter_key=run.content.chapter.contract.chapter_key,
                rows=run.rows(),
                assets=run.content.chapter.assets,
                contract=run.content.chapter.contract,
                initial_state=run.content.chapter.definition.initial_state,
            ),
        )

    def _require_run(self, run_id: str) -> _StoredRun:
        try:
            return self._runs[run_id]
        except KeyError as error:
            raise UnknownRun(f"unknown run: {run_id}") from error

    @staticmethod
    def _check_state_version(run: _StoredRun, expected: int) -> None:
        if run.state_version != expected:
            raise ConcurrentRunUpdate(f"state_version is {run.state_version}, not {expected}")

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
        with self._lock:
            run = self._require_run(run_id)
            self._check_state_version(run, expected_state_version)
            if require_no_active_generation and any(
                job.run_id == run_id and job.status in _ACTIVE_GENERATION_STATUSES
                for job in self._generation_jobs.values()
            ):
                raise GenerationInProgress(f"generation already active for run: {run_id}")
            before_rows = snapshot_to_rows(before)
            after_rows = snapshot_to_rows(after)
            plan = _plan_appends(run, before_rows, after_rows)
            turn_no: int | None = None
            if client_message_id is not None:
                added = plan["dialogue_turns"]
                if len(added) != 1:
                    raise ChapterRepositoryError(
                        "a client_message_id needs exactly one added dialogue turn"
                    )
                turn_no = int(added[0]["turn_no"])
                # `uq_dialogue_turns_client_msg`와 같은 의미 — run 스코프다.
                if client_message_id in run.client_message_turns:
                    raise ChapterRepositoryError(
                        f"client_message_id already used in this run: {client_message_id}"
                    )
            _apply(run, plan, after_rows)
            # aggregate와 커서는 건드리지 않는다 — 이 스냅샷이 최신 projection을 못 봤을 수
            # 있고 state_version CAS는 그것을 막아주지 않는다(포트 docstring의 쓰기 분할).
            _write_transition_fields(run, after_rows)
            if run.status not in OPEN_STATUSES and run.completed_at is None:
                run.completed_at = datetime.fromtimestamp(self._clock(), tz=UTC)
            if client_message_id is not None and turn_no is not None:
                run.client_message_turns[client_message_id] = turn_no
            run.state_version = expected_state_version + 1
            return run.state_version

    @staticmethod
    def _stored_assessment(run: _StoredRun, turn_no: int) -> dict | None:
        for row in run.turn_assessments:
            if row["turn_no"] == turn_no and row["assessor_version"] == run.assessor_version:
                return row
        return None

    def _is_resolving(self, run_id: str) -> bool:
        run = self._runs.get(run_id)
        return run is not None and run.status == ChapterStatus.RESOLVING.value

    def _enqueue(self, run_id: str, turn_no: int) -> None:
        self._job_seq += 1
        self._jobs[(run_id, turn_no)] = _Job(
            run_id=run_id,
            turn_no=turn_no,
            created_seq=self._job_seq,
            created_at=self._clock(),
        )

    def _require_job(self, run_id: str, turn_no: int) -> _Job:
        try:
            return self._jobs[(run_id, turn_no)]
        except KeyError as error:
            raise ChapterRepositoryError(
                f"unknown assessment job: {run_id} turn {turn_no}"
            ) from error


def _assessment_payload(rows: RunRows, turn_no: int) -> dict:
    for row in rows.turn_assessments:
        if row["turn_no"] == turn_no:
            return row["payload"]
    raise ChapterRepositoryError(f"after snapshot has no assessment for turn {turn_no}")


__all__ = ["InMemoryChapterRunRepository"]
