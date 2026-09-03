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
`tests/test_split_run_repository_contract.py`가 그것을 고정한다.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from threading import RLock
from uuid import UUID, uuid4

from relationship_quest_chat.adapters.storage.chapter_serde import (
    RunRows,
    snapshot_from_rows,
    snapshot_to_rows,
)
from relationship_quest_chat.domain.chapter.models import ChapterStatus
from relationship_quest_chat.domain.chapter.snapshot import ChapterSnapshot
from relationship_quest_chat.domain.content.aggregates import RunContentBundle
from relationship_quest_chat.domain.turn_output import (
    TERMINAL_GENERATION_EVENTS,
    GenerationAttemptDisposition,
    GenerationAttemptStart,
    GenerationEventType,
    GenerationExecutionMode,
    GenerationJob,
    GenerationStatus,
    GenerationTextCommit,
    OpeningSource,
    PresentationJob,
    PresentationStatus,
    TerminalDeliveryJob,
    TerminalDeliveryStatus,
    TextSegment,
    TurnOutput,
    TurnOutputEvent,
    character_text_segments,
    generation_user_text_equal,
)
from relationship_quest_chat.ports.chapter_run_repository import (
    MAX_PENDING_ASSESSMENTS,
    ActivePlaythroughExists,
    AssessmentBacklog,
    AssessmentJob,
    ChapterRepositoryError,
    ConcurrentRunUpdate,
    ConflictingAssessment,
    GenerationInProgress,
    IdempotencyKeyReused,
    NewRun,
    OpeningWindowClosed,
    OpenRunExists,
    PersistedRun,
    PlaythroughSummary,
    StaleAssessmentClaim,
    StaleGenerationClaim,
    TurnSuperseded,
    UnknownRun,
    validate_run_content_bundle,
)
from relationship_quest_chat.ports.content_registry import ContentDefinitionSource
from relationship_quest_chat.ports.presentation_repository import PresentationRunContext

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
    quest_session_id: str
    character_uid: UUID
    chapter_uid: UUID
    chapter_key: str
    meeting_context: str | None
    voice_set: str | None
    user_display_name: str | None
    background: str | None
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
    status: str = JOB_PENDING
    attempts: int = 0
    claim_version: int = 0
    next_retry_at: float | None = None
    lease_expires_at: float | None = None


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


@dataclass(slots=True)
class _PresentationJob:
    job_id: str
    run_id: str
    turn_no: int
    generation_attempt: int
    segments: tuple[TextSegment, ...]
    tts_client_id: str | None
    preset_id: str | None
    status: PresentationStatus = PresentationStatus.PENDING
    attempts: int = 0
    claim_version: int = 0
    next_retry_at: float | None = None
    lease_expires_at: float | None = None
    last_error_code: str | None = None
    created_at: float = 0.0


@dataclass(slots=True)
class _TerminalDeliveryJob:
    event_id: int
    job_id: str
    run_id: str
    turn_no: int
    user_id: str
    client_message_id: str
    event_type: str
    generation_attempt: int
    execution_mode: GenerationExecutionMode
    payload: Mapping[str, object]
    status: TerminalDeliveryStatus = TerminalDeliveryStatus.PENDING
    attempts: int = 0
    claim_version: int = 0
    next_retry_at: float | None = None
    lease_expires_at: float | None = None
    last_error_code: str | None = None
    created_at: float = 0.0


@dataclass(slots=True)
class _StoredPlaythrough:
    user_id: str
    character_uid: UUID
    content_release_id: str | None
    created_at: datetime
    last_activity_at: datetime
    status: str = "ACTIVE"
    completed_at: datetime | None = None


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


class InMemoryChapterRunRepository:
    """개발·테스트용 `ChapterRunRepository`. 스레드 안전하고 상태는 프로세스 수명뿐이다."""

    def __init__(
        self,
        clock: Callable[[], float] = time.time,
        *,
        content_source: ContentDefinitionSource | None = None,
    ) -> None:
        self._clock = clock
        self._content_source = content_source
        self._lock = RLock()
        self._runs: dict[str, _StoredRun] = {}
        # Historical attribute name retained internally; values model playthroughs,
        # never login/auth sessions.
        self._sessions: dict[str, _StoredPlaythrough] = {}
        self._active_playthrough_by_owner_character: dict[tuple[str, UUID], str] = {}
        self._jobs: dict[tuple[str, int], _Job] = {}
        self._job_seq = 0
        self._generation_jobs: dict[str, _GenerationJob] = {}
        self._generation_by_client_message: dict[tuple[str, str], str] = {}
        self._generation_events: list[TurnOutputEvent] = []
        self._generation_outputs: dict[str, TurnOutput] = {}
        self._generation_terminal_events: dict[str, TurnOutputEvent] = {}
        self._generation_event_id = 0
        self._generation_seq = 0
        self._presentation_jobs: dict[str, _PresentationJob] = {}
        self._terminal_delivery_jobs: dict[int, _TerminalDeliveryJob] = {}

    def bind_content_source(self, source: ContentDefinitionSource) -> None:
        """Supply the rehydration source when the repository was built independently."""

        if self._content_source is None:
            self._content_source = source

    # -- 생성·조회 ---------------------------------------------------------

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
            # 저장소가 보는 판별자는 **부재값** 하나다: gate table이 없으면 게이트도
            # 정산도 없는 run(자유 통화)이므로 이미 완주한 playthrough에 붙을 수 있고
            # playthrough가 고정한 release와 달라도 된다. `mode`는 읽지 않는다.
            gated = initial_snapshot.contract.gate_table is not None
            session = self._sessions.get(new_run.quest_session_id)
            owner_character = (new_run.user_id, new_run.character_uid)
            if new_run.new_quest_session:
                if session is not None:
                    raise ChapterRepositoryError(
                        f"quest session already exists: {new_run.quest_session_id}"
                    )
                if owner_character in self._active_playthrough_by_owner_character:
                    raise ActivePlaythroughExists(
                        "user already has an active playthrough for character: "
                        f"{new_run.character_uid}"
                    )
            elif session is None:
                raise ChapterRepositoryError(f"unknown quest session: {new_run.quest_session_id}")
            elif gated and (
                session.user_id,
                session.character_uid,
                session.content_release_id,
            ) != (
                new_run.user_id,
                new_run.character_uid,
                new_run.content.ref.release_id,
            ):
                raise ChapterRepositoryError("quest session belongs to another lineage")
            # 아래 두 갈래의 PostgreSQL 쌍둥이는
            # `adapters/storage/postgres/repository.py`의 `_ensure_playthrough(..., gated=)`다.
            # 한쪽만 고치면 계약이 갈라지므로 반드시 함께 바꾼다.
            elif not gated and (session.user_id, session.character_uid) != owner_character:
                raise ChapterRepositoryError(
                    "quest session belongs to another owner or character"
                )
            elif gated and session.status != "ACTIVE":
                raise ChapterRepositoryError(
                    f"quest session is not active: {new_run.quest_session_id}"
                )
            elif not gated and session.status not in {"ACTIVE", "COMPLETED"}:
                raise ChapterRepositoryError(
                    f"quest session cannot host a free chat: {session.status}"
                )
            for open_id, run in self._runs.items():
                if run.quest_session_id == new_run.quest_session_id and run.status in OPEN_STATUSES:
                    raise OpenRunExists(f"quest session still has an open run: {open_id}")

            rows = snapshot_to_rows(initial_snapshot)
            now = datetime.fromtimestamp(self._clock(), tz=UTC)
            new_playthrough = (
                _StoredPlaythrough(
                    user_id=new_run.user_id,
                    character_uid=new_run.character_uid,
                    content_release_id=new_run.content.ref.release_id,
                    created_at=now,
                    last_activity_at=now,
                )
                if new_run.new_quest_session
                else None
            )
            stored_run = _StoredRun(
                user_id=new_run.user_id,
                quest_session_id=new_run.quest_session_id,
                character_uid=new_run.character_uid,
                chapter_uid=new_run.chapter_uid,
                chapter_key=initial_snapshot.contract.chapter_key,
                meeting_context=new_run.meeting_context,
                voice_set=new_run.voice_set,
                user_display_name=new_run.user_display_name,
                background=new_run.background,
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
            if new_playthrough is not None:
                self._sessions[new_run.quest_session_id] = new_playthrough
                self._active_playthrough_by_owner_character[owner_character] = (
                    new_run.quest_session_id
                )
            self._runs[new_run.run_id] = stored_run

    def load_run(self, run_id: str, *, user_id: str | None = None) -> PersistedRun:
        with self._lock:
            run = self._runs.get(run_id)
            # 소유자 불일치는 존재 은닉이다 — 403이 아니라 404.
            if run is None or (user_id is not None and run.user_id != user_id):
                raise UnknownRun(f"unknown run: {run_id}")
            return self._persisted(run_id, run)

    def load_presentation_context(self, run_id: str) -> PresentationRunContext:
        with self._lock:
            run = self._runs.get(run_id)
            if run is None:
                raise UnknownRun(f"unknown run: {run_id}")
            transcript: list[dict[str, str]] = []
            opening = run.run_fields.get("opening_dialogue")
            if opening:
                transcript.append({"role": "character", "text": opening})
            for turn in run.dialogue_turns:
                transcript.append({"role": "user", "text": turn["user_message"]})
                transcript.append(
                    {"role": "character", "text": turn["character_dialogue"]}
                )
            return PresentationRunContext(
                character_uid=run.character_uid,
                user_id=run.user_id,
                voice_set=run.voice_set,
                transcript=tuple(transcript),
            )

    def list_runs(self, *, user_id: str, character_uid: UUID) -> tuple[PersistedRun, ...]:
        _require_uuid(character_uid, "character_uid")
        with self._lock:
            return tuple(
                self._persisted(run_id, run)
                for run_id, run in self._runs.items()
                if run.user_id == user_id and run.character_uid == character_uid
            )

    def list_playthroughs(
        self,
        *,
        user_id: str,
        limit: int,
        before: tuple[datetime, str] | None = None,
    ) -> tuple[PlaythroughSummary, ...]:
        with self._lock:
            items = [
                (playthrough_id, playthrough)
                for playthrough_id, playthrough in self._sessions.items()
                if playthrough.user_id == user_id
                and (before is None or (playthrough.last_activity_at, playthrough_id) < before)
            ]
            items.sort(key=lambda item: (item[1].last_activity_at, item[0]), reverse=True)
            summaries: list[PlaythroughSummary] = []
            for playthrough_id, playthrough in items[:limit]:
                runs = [
                    (run_id, run)
                    for run_id, run in self._runs.items()
                    if run.quest_session_id == playthrough_id
                ]
                latest = runs[-1] if runs else None
                summaries.append(
                    PlaythroughSummary(
                        playthrough_id=playthrough_id,
                        character_uid=playthrough.character_uid,
                        content_release_id=playthrough.content_release_id,
                        status=playthrough.status,
                        created_at=playthrough.created_at,
                        last_activity_at=playthrough.last_activity_at,
                        run_count=len(runs),
                        latest_run_id=latest[0] if latest else None,
                        latest_chapter_uid=latest[1].chapter_uid if latest else None,
                        completed_at=playthrough.completed_at,
                    )
                )
            return tuple(summaries)

    def find_active_playthrough(
        self, *, user_id: str, character_uid: UUID
    ) -> PlaythroughSummary | None:
        return self._find_playthrough(
            user_id=user_id,
            character_uid=character_uid,
            status="ACTIVE",
        )

    def find_latest_completed_playthrough(
        self, *, user_id: str, character_uid: UUID
    ) -> PlaythroughSummary | None:
        return self._find_playthrough(
            user_id=user_id,
            character_uid=character_uid,
            status="COMPLETED",
        )

    def _find_playthrough(
        self, *, user_id: str, character_uid: UUID, status: str
    ) -> PlaythroughSummary | None:
        _require_uuid(character_uid, "character_uid")
        with self._lock:
            if status == "ACTIVE":
                playthrough_id = self._active_playthrough_by_owner_character.get(
                    (user_id, character_uid)
                )
                candidates = (
                    []
                    if playthrough_id is None
                    else [(playthrough_id, self._sessions[playthrough_id])]
                )
            else:
                candidates = [
                    (playthrough_id, playthrough)
                    for playthrough_id, playthrough in self._sessions.items()
                    if playthrough.user_id == user_id
                    and playthrough.character_uid == character_uid
                    and playthrough.status == status
                ]
            if not candidates:
                return None
            playthrough_id, playthrough = max(
                candidates, key=lambda item: (item[1].last_activity_at, item[0])
            )
            runs = [
                (run_id, run)
                for run_id, run in self._runs.items()
                if run.quest_session_id == playthrough_id
            ]
            latest = max(runs, key=lambda item: (item[1].started_at, item[0])) if runs else None
            return PlaythroughSummary(
                playthrough_id=playthrough_id,
                character_uid=playthrough.character_uid,
                content_release_id=playthrough.content_release_id,
                status=playthrough.status,
                created_at=playthrough.created_at,
                last_activity_at=playthrough.last_activity_at,
                run_count=len(runs),
                latest_run_id=latest[0] if latest else None,
                latest_chapter_uid=latest[1].chapter_uid if latest else None,
                completed_at=playthrough.completed_at,
            )

    def list_playthrough_runs(
        self, *, playthrough_id: str, user_id: str
    ) -> tuple[PersistedRun, ...]:
        with self._lock:
            playthrough = self._sessions.get(playthrough_id)
            if playthrough is None or playthrough.user_id != user_id:
                raise UnknownRun(f"unknown playthrough: {playthrough_id}")
            # 포트 계약: `(started_at, run_id)` 오름차순. dict 삽입 순서에 기대지 않는다.
            return tuple(
                self._persisted(run_id, run)
                for run_id, run in sorted(
                    (
                        (run_id, run)
                        for run_id, run in self._runs.items()
                        if run.quest_session_id == playthrough_id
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
            self._touch_playthrough(run)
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
        self._touch_playthrough(run)

    def begin_final(
        self,
        run_id: str,
        *,
        expected_state_version: int,
        before: ChapterSnapshot,
        after: ChapterSnapshot,
    ) -> int:
        """proposal 행 기록 + `ACTIVE → RESOLVING`."""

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
        complete_playthrough: bool = False,
    ) -> int:
        """최종 대사 행 + objective 이벤트 + `COMPLETED`.

        FINAL 행은 이 차분에서 처음 생기므로 종단 턴의 멱등 키도 여기서 저장한다.
        """

        if complete_playthrough and (
            after.settlement is None or after.settlement.outcome.value != "PASS"
        ):
            raise ChapterRepositoryError("only a PASS completion may complete a playthrough")
        return self._transition(
            run_id,
            expected_state_version,
            before,
            after,
            client_message_id,
            complete_playthrough=complete_playthrough,
        )

    # -- asynchronous turn output generation -----------------------------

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

    def start_generation_attempt(
        self,
        run_id: str,
        client_message_id: str,
        user_text: str,
        *,
        execution_mode: GenerationExecutionMode,
        tts_client_id: str | None,
        lease_seconds: float,
    ) -> GenerationAttemptStart:
        with self._lock:
            run = self._require_run(run_id)
            key = (run_id, client_message_id)
            existing_id = self._generation_by_client_message.get(key)
            if existing_id is not None:
                job = self._generation_jobs[existing_id]
                if not generation_user_text_equal(job.user_text, user_text):
                    raise IdempotencyKeyReused("client message id was reused")
                if job.status is GenerationStatus.READY:
                    return GenerationAttemptStart(
                        self._generation_job(job),
                        GenerationAttemptDisposition.READY_REPLAY,
                        terminal=self._generation_terminal_events[job.job_id],
                    )
                if job.status is not GenerationStatus.FAILED:
                    raise GenerationInProgress(f"generation already active for run: {run_id}")
                if not job.last_error_retryable:
                    return GenerationAttemptStart(
                        self._generation_job(job),
                        GenerationAttemptDisposition.FAILED_REPLAY,
                        terminal=self._generation_terminal_events[job.job_id],
                    )
                if self.pending_assessment_count(run_id) >= MAX_PENDING_ASSESSMENTS:
                    raise AssessmentBacklog("assessment backlog is full")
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
            if any(
                job.run_id == run_id and job.status in _ACTIVE_GENERATION_STATUSES
                for job in self._generation_jobs.values()
            ):
                raise GenerationInProgress(f"generation already active for run: {run_id}")
            if self.pending_assessment_count(run_id) >= MAX_PENDING_ASSESSMENTS:
                raise AssessmentBacklog("assessment backlog is full")
            self._generation_seq += 1
            job = _GenerationJob(
                job_id=f"gen_{uuid4().hex}",
                run_id=run_id,
                turn_no=int(run.run_fields["current_turn_no"]) + 1,
                client_message_id=client_message_id,
                user_text=user_text,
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
            return GenerationAttemptStart(
                self._generation_job(job),
                GenerationAttemptDisposition.STARTED,
                accepted=accepted,
            )

    def opening_generation_job(self, run_id: str) -> GenerationJob | None:
        with self._lock:
            job = self._opening_job_locked(run_id)
            return self._generation_job(job) if job is not None else None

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
    ) -> GenerationAttemptStart:
        with self._lock:
            run = self._require_run(run_id)
            key = (run_id, client_message_id)
            existing_id = self._generation_by_client_message.get(key)
            if existing_id is not None:
                existing = self._generation_jobs[existing_id]
                if existing.turn_no != 0:
                    raise IdempotencyKeyReused("client message id was reused")
            opening = self._opening_job_locked(run_id)
            pinned = run.run_fields.get("opening_dialogue")
            if pinned:
                if opening is not None:
                    return self._replay_opening_job(
                        opening, execution_mode, tts_client_id, lease_seconds, retry=False
                    )
                return self._synthesize_pinned_opening(
                    run_id,
                    client_message_id,
                    execution_mode=execution_mode,
                    tts_client_id=tts_client_id,
                    opening_text=str(pinned),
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
                    raise GenerationInProgress(
                        f"generation already active for run: {run_id}"
                    )
                return self._replay_opening_job(
                    opening, execution_mode, tts_client_id, lease_seconds, retry=True
                )
            if any(
                job.run_id == run_id and job.status in _ACTIVE_GENERATION_STATUSES
                for job in self._generation_jobs.values()
            ):
                raise GenerationInProgress(f"generation already active for run: {run_id}")
            return self._insert_opening_job(
                run_id,
                client_message_id,
                execution_mode=execution_mode,
                tts_client_id=tts_client_id,
                lease_seconds=lease_seconds,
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
                self._touch_playthrough(run)
            job.status = GenerationStatus.READY
            job.committed_turn_no = 0
            job.committed_segments = segments
            job.lease_expires_at = None
            job.last_error_code = None
            job.last_error_retryable = None
            self._presentation_jobs[job_id] = _PresentationJob(
                job_id=job_id,
                run_id=job.run_id,
                turn_no=0,
                generation_attempt=claim_attempt,
                segments=segments,
                tts_client_id=job.tts_client_id,
                preset_id=job.preset_id,
                created_at=self._clock(),
            )
            sentence_events = tuple(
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
            return self._replay_opening_job(existing, execution_mode, tts_client_id, 0, retry=False)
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
        self._append_generation_event(
            job,
            "accepted",
            {
                "status": "GENERATING",
                "attempt": 1,
                "executionMode": execution_mode.value,
            },
        )
        for seq, segment in enumerate(segments):
            self._append_generation_event(
                job,
                GenerationEventType.SENTENCE.value,
                {
                    "attempt": 1,
                    "seq": seq,
                    "segmentId": segment.segment_id,
                    "text": segment.text,
                },
            )
        terminal = self._append_generation_event(
            job,
            GenerationEventType.OUTPUT_READY.value,
            {
                "attempt": 1,
                "turnNo": 0,
                "segments": [
                    {"segmentId": item.segment_id, "text": item.text} for item in segments
                ],
                "source": OpeningSource.PINNED.value,
            },
        )
        self._generation_terminal_events[job.job_id] = terminal
        self._presentation_jobs[job.job_id] = _PresentationJob(
            job_id=job.job_id,
            run_id=job.run_id,
            turn_no=0,
            generation_attempt=1,
            segments=segments,
            tts_client_id=tts_client_id,
            preset_id=job.preset_id,
            created_at=self._clock(),
        )
        return GenerationAttemptStart(
            self._generation_job(job),
            GenerationAttemptDisposition.READY_REPLAY,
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
            self._touch_playthrough(run)
            job.status = GenerationStatus.TEXT_COMMITTED
            job.committed_turn_no = job.turn_no
            job.committed_segments = segments
            return self._generation_job(job)

    def complete_generation(
        self, job_id: str, output: TurnOutput, *, correlation_id: str, claim_attempt: int
    ) -> TurnOutputEvent:
        with self._lock:
            job = self._require_generation_job(job_id)
            if job.status is GenerationStatus.READY:
                return self._generation_terminal_events[job_id]
            self._require_active_generation_claim(job, claim_attempt)
            if output.run_id != job.run_id or output.turn_no != job.turn_no:
                raise ChapterRepositoryError("turn output does not belong to generation job")
            if job_id in self._generation_outputs:
                raise ChapterRepositoryError(f"turn output already exists for job: {job_id}")
            self._generation_outputs[job_id] = output
            job.status = GenerationStatus.READY
            job.lease_expires_at = None
            event = self._append_generation_event(
                job,
                "output_ready",
                {
                    "attempt": claim_attempt,
                    "turnOutputId": job.job_id,
                    "segments": [
                        {"segmentId": segment.segment_id, "text": segment.text}
                        for segment in output.segments
                    ],
                    "audioRefs": list(output.audio_refs),
                    "presetRef": output.preset_ref,
                    "videoRef": output.video_ref,
                    "correlationId": correlation_id,
                },
            )
            self._generation_terminal_events[job_id] = event
            return event

    def commit_generation_text(
        self,
        job_id: str,
        *,
        before: ChapterSnapshot,
        after: ChapterSnapshot,
        expected_state_version: int,
        claim_attempt: int,
        segments: tuple[TextSegment, ...],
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
            self._touch_playthrough(run)
            job.status = GenerationStatus.READY
            job.committed_turn_no = job.turn_no
            job.committed_segments = segments
            job.lease_expires_at = None
            job.last_error_code = None
            job.last_error_retryable = None
            self._presentation_jobs[job_id] = _PresentationJob(
                job_id=job_id,
                run_id=job.run_id,
                turn_no=job.turn_no,
                generation_attempt=claim_attempt,
                segments=segments,
                tts_client_id=job.tts_client_id,
                preset_id=job.preset_id,
                created_at=self._clock(),
            )
            sentence_events = tuple(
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

    def pending_assessment_count(self, run_id: str) -> int:
        with self._lock:
            return sum(
                1 for job in self._jobs.values() if job.run_id == run_id and job.status != JOB_DONE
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

    def recover_expired_generation_leases(self) -> int:
        with self._lock:
            now = self._clock()
            recovered = 0
            for job in self._generation_jobs.values():
                if (
                    job.status
                    in {
                        GenerationStatus.GENERATING_TEXT,
                        GenerationStatus.TEXT_COMMITTED,
                        GenerationStatus.PREPARING_TURN_OUTPUT,
                    }
                    and job.lease_expires_at is not None
                    and job.lease_expires_at <= now
                ):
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
                        {
                            "errorCode": job.last_error_code,
                            "retryable": True,
                            "attempt": job.attempts,
                        },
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

    def claim_presentation_jobs(
        self, *, batch: int, lease_seconds: float
    ) -> tuple[PresentationJob, ...]:
        if batch <= 0:
            return ()
        with self._lock:
            now = self._clock()
            ready = sorted(
                (
                    job
                    for job in self._presentation_jobs.values()
                    if job.status in {PresentationStatus.PENDING, PresentationStatus.FAILED}
                    and (job.status is PresentationStatus.PENDING or job.next_retry_at is not None)
                    and (job.next_retry_at is None or job.next_retry_at <= now)
                ),
                key=lambda item: (item.turn_no, item.job_id),
            )[:batch]
            for job in ready:
                job.status = PresentationStatus.RUNNING
                job.attempts += 1
                job.claim_version += 1
                job.lease_expires_at = now + lease_seconds
            return tuple(self._presentation_job(job) for job in ready)

    def renew_presentation_lease(
        self, job_id: str, *, claim_version: int, lease_seconds: float
    ) -> PresentationJob:
        with self._lock:
            job = self._require_presentation_claim(job_id, claim_version)
            job.lease_expires_at = self._clock() + lease_seconds
            return self._presentation_job(job)

    def complete_presentation(
        self, job_id: str, output: TurnOutput, *, claim_version: int
    ) -> tuple[TurnOutputEvent, ...]:
        with self._lock:
            job = self._presentation_jobs[job_id]
            if job.status is PresentationStatus.DONE:
                return tuple(
                    event
                    for event in self._generation_events
                    if event.job_id == job_id
                    and event.event_type
                    in {GenerationEventType.AUDIO.value, GenerationEventType.VIDEO.value}
                    and event.payload.get("attempt") == job.generation_attempt
                )
            self._require_presentation_claim(job_id, claim_version)
            if output.run_id != job.run_id or output.turn_no != job.turn_no:
                raise ChapterRepositoryError("presentation output belongs to another turn")
            self._generation_outputs.setdefault(job_id, output)
            generation = self._require_generation_job(job_id)
            events = tuple(
                self._append_generation_event(
                    generation,
                    GenerationEventType.AUDIO.value,
                    {
                        "attempt": job.generation_attempt,
                        "seq": seq,
                        "segmentId": segment.segment_id,
                        "audioRef": output.audio_refs[seq],
                    },
                )
                for seq, segment in enumerate(output.segments)
            ) + (
                self._append_generation_event(
                    generation,
                    GenerationEventType.VIDEO.value,
                    {
                        "attempt": job.generation_attempt,
                        "videoRef": output.video_ref,
                        "presetRef": output.preset_ref,
                    },
                ),
            )
            job.status = PresentationStatus.DONE
            job.lease_expires_at = None
            job.next_retry_at = None
            return events

    def fail_presentation_job(
        self,
        job_id: str,
        *,
        claim_version: int,
        error_code: str,
        retry_delay_seconds: float | None,
    ) -> None:
        with self._lock:
            job = self._require_presentation_claim(job_id, claim_version)
            job.status = PresentationStatus.FAILED
            job.lease_expires_at = None
            job.last_error_code = error_code
            job.next_retry_at = (
                None if retry_delay_seconds is None else self._clock() + retry_delay_seconds
            )

    def recover_expired_presentation_leases(self) -> int:
        with self._lock:
            now = self._clock()
            recovered = 0
            for job in self._presentation_jobs.values():
                if (
                    job.status is PresentationStatus.RUNNING
                    and job.lease_expires_at is not None
                    and job.lease_expires_at <= now
                ):
                    job.status = PresentationStatus.PENDING
                    job.lease_expires_at = None
                    recovered += 1
            return recovered

    def _require_presentation_claim(self, job_id: str, claim_version: int) -> _PresentationJob:
        try:
            job = self._presentation_jobs[job_id]
        except KeyError as error:
            raise ChapterRepositoryError(f"unknown presentation job: {job_id}") from error
        if (
            job.status is not PresentationStatus.RUNNING
            or job.claim_version != claim_version
            or job.lease_expires_at is None
            or job.lease_expires_at <= self._clock()
        ):
            raise StaleGenerationClaim(f"stale presentation claim: {job_id}")
        return job

    # -- terminal delivery (outbox to api-svc) --------------------------------

    def claim_terminal_delivery_jobs(
        self, *, batch: int, lease_seconds: float
    ) -> tuple[TerminalDeliveryJob, ...]:
        if batch <= 0:
            return ()
        with self._lock:
            now = self._clock()
            ready = sorted(
                (
                    job
                    for job in self._terminal_delivery_jobs.values()
                    if job.status in {TerminalDeliveryStatus.PENDING, TerminalDeliveryStatus.FAILED}
                    and (
                        job.status is TerminalDeliveryStatus.PENDING
                        or job.next_retry_at is not None
                    )
                    and (job.next_retry_at is None or job.next_retry_at <= now)
                ),
                key=lambda item: item.event_id,
            )[:batch]
            for job in ready:
                job.status = TerminalDeliveryStatus.RUNNING
                job.attempts += 1
                job.claim_version += 1
                job.lease_expires_at = now + lease_seconds
            return tuple(self._terminal_delivery_job(job) for job in ready)

    def renew_terminal_delivery_lease(
        self, event_id: int, *, claim_version: int, lease_seconds: float
    ) -> TerminalDeliveryJob:
        with self._lock:
            job = self._require_terminal_delivery_claim(event_id, claim_version)
            job.lease_expires_at = self._clock() + lease_seconds
            return self._terminal_delivery_job(job)

    def complete_terminal_delivery(self, event_id: int, *, claim_version: int) -> None:
        with self._lock:
            try:
                job = self._terminal_delivery_jobs[event_id]
            except KeyError as error:
                raise ChapterRepositoryError(
                    f"unknown terminal delivery job: {event_id}"
                ) from error
            if job.status is TerminalDeliveryStatus.DONE:
                return
            self._require_terminal_delivery_claim(event_id, claim_version)
            job.status = TerminalDeliveryStatus.DONE
            job.lease_expires_at = None
            job.next_retry_at = None
            job.last_error_code = None

    def fail_terminal_delivery_job(
        self,
        event_id: int,
        *,
        claim_version: int,
        error_code: str,
        retry_delay_seconds: float | None,
    ) -> None:
        with self._lock:
            job = self._require_terminal_delivery_claim(event_id, claim_version)
            job.status = TerminalDeliveryStatus.FAILED
            job.lease_expires_at = None
            job.last_error_code = error_code
            job.next_retry_at = (
                None if retry_delay_seconds is None else self._clock() + retry_delay_seconds
            )

    def recover_expired_terminal_delivery_leases(self) -> int:
        with self._lock:
            now = self._clock()
            recovered = 0
            for job in self._terminal_delivery_jobs.values():
                if (
                    job.status is TerminalDeliveryStatus.RUNNING
                    and job.lease_expires_at is not None
                    and job.lease_expires_at <= now
                ):
                    job.status = TerminalDeliveryStatus.PENDING
                    job.lease_expires_at = None
                    recovered += 1
            return recovered

    def _require_terminal_delivery_claim(
        self, event_id: int, claim_version: int
    ) -> _TerminalDeliveryJob:
        try:
            job = self._terminal_delivery_jobs[event_id]
        except KeyError as error:
            raise ChapterRepositoryError(f"unknown terminal delivery job: {event_id}") from error
        if (
            job.status is not TerminalDeliveryStatus.RUNNING
            or job.claim_version != claim_version
            or job.lease_expires_at is None
            or job.lease_expires_at <= self._clock()
        ):
            raise StaleGenerationClaim(f"stale terminal delivery claim: {event_id}")
        return job

    @staticmethod
    def _terminal_delivery_job(job: _TerminalDeliveryJob) -> TerminalDeliveryJob:
        return TerminalDeliveryJob(
            event_id=job.event_id,
            job_id=job.job_id,
            run_id=job.run_id,
            turn_no=job.turn_no,
            user_id=job.user_id,
            client_message_id=job.client_message_id,
            event_type=job.event_type,
            generation_attempt=job.generation_attempt,
            execution_mode=job.execution_mode,
            payload=job.payload,
            status=job.status,
            attempts=job.attempts,
            claim_version=job.claim_version,
            created_at=job.created_at,
        )

    def _enqueue_terminal_delivery(self, job: _GenerationJob, event: TurnOutputEvent) -> None:
        attempt = event.payload.get("attempt")
        if not isinstance(attempt, int) or isinstance(attempt, bool):
            attempt = job.attempts
        self._terminal_delivery_jobs.setdefault(
            event.event_id,
            _TerminalDeliveryJob(
                event_id=event.event_id,
                job_id=job.job_id,
                run_id=job.run_id,
                turn_no=job.turn_no,
                user_id=self._runs[job.run_id].user_id,
                client_message_id=job.client_message_id,
                event_type=event.event_type,
                generation_attempt=attempt,
                execution_mode=job.execution_mode,
                payload=event.payload,
                created_at=self._clock(),
            ),
        )

    @staticmethod
    def _presentation_job(job: _PresentationJob) -> PresentationJob:
        return PresentationJob(
            job_id=job.job_id,
            run_id=job.run_id,
            turn_no=job.turn_no,
            generation_attempt=job.generation_attempt,
            segments=job.segments,
            tts_client_id=job.tts_client_id,
            preset_id=job.preset_id,
            status=job.status,
            attempts=job.attempts,
            claim_version=job.claim_version,
            created_at=job.created_at,
        )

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
        )
        self._generation_events.append(event)
        if event_type in TERMINAL_GENERATION_EVENTS:
            self._enqueue_terminal_delivery(job, event)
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
                and (job.next_retry_at is None or job.next_retry_at <= now)
            ]
            # final barrier가 기다리는 run이 먼저다. 상태는 집는 시점에 다시 읽는다.
            ready.sort(
                key=lambda job: (0 if self._is_resolving(job.run_id) else 1, job.created_seq)
            )
            claimed = ready[:batch]
            for job in claimed:
                job.status = JOB_RUNNING
                job.claim_version += 1
                job.lease_expires_at = now + lease_seconds
            return tuple(
                AssessmentJob(
                    run_id=job.run_id,
                    turn_no=job.turn_no,
                    attempts=job.attempts,
                    claim_version=job.claim_version,
                )
                for job in claimed
            )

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

    def fail_assessment_job(
        self,
        run_id: str,
        turn_no: int,
        *,
        retry_delay_seconds: float | None,
        claim_version: int,
    ) -> None:
        """`retry_delay_seconds=None`이면 FAILED 확정, 아니면 backoff 뒤 재시도."""

        with self._lock:
            job = self._require_job(run_id, turn_no)
            self._require_active_assessment_claim(job, claim_version)
            job.lease_expires_at = None
            if retry_delay_seconds is None:
                job.status = JOB_FAILED
                job.next_retry_at = None
                return
            job.attempts += 1
            job.status = JOB_PENDING
            job.next_retry_at = self._clock() + retry_delay_seconds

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
            waits = [
                now - job.created_at for job in self._jobs.values() if job.status == JOB_PENDING
            ]
            failed = sum(1 for job in self._jobs.values() if job.status == JOB_FAILED)
            if not waits:
                return (0, failed, None)
            return (len(waits), failed, max(waits))

    # -- 내부 -------------------------------------------------------------

    def _persisted(self, run_id: str, run: _StoredRun) -> PersistedRun:
        return PersistedRun(
            run_id=run_id,
            user_id=run.user_id,
            quest_session_id=run.quest_session_id,
            character_uid=run.character_uid,
            chapter_uid=run.chapter_uid,
            meeting_context=run.meeting_context,
            voice_set=run.voice_set,
            user_display_name=run.user_display_name,
            background=run.background,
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
        complete_playthrough: bool = False,
    ) -> int:
        with self._lock:
            run = self._require_run(run_id)
            self._check_state_version(run, expected_state_version)
            if complete_playthrough:
                playthrough = self._sessions[run.quest_session_id]
                if playthrough.status != "ACTIVE":
                    raise ChapterRepositoryError("playthrough is not active at completion")
                owner_character = (playthrough.user_id, playthrough.character_uid)
                if (
                    self._active_playthrough_by_owner_character.get(owner_character)
                    != run.quest_session_id
                ):
                    raise ChapterRepositoryError("active playthrough index is inconsistent")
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
            self._touch_playthrough(run)
            if complete_playthrough:
                playthrough = self._sessions[run.quest_session_id]
                playthrough.status = "COMPLETED"
                playthrough.completed_at = playthrough.last_activity_at
                del self._active_playthrough_by_owner_character[owner_character]
            return run.state_version

    def _touch_playthrough(self, run: _StoredRun) -> None:
        playthrough = self._sessions[run.quest_session_id]
        playthrough.last_activity_at = datetime.fromtimestamp(self._clock(), tz=UTC)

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
