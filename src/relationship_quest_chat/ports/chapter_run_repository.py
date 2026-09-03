"""Persistence port for split chapter runs (spec §5/§6).

Transaction boundaries mirror spec §6: each method is one atomic unit.
Adapters own the mapping; domain objects never learn about rows.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID

from relationship_quest_chat.domain.chapter.snapshot import ChapterSnapshot
from relationship_quest_chat.domain.content.aggregates import RunContentBundle
from relationship_quest_chat.domain.turn_output import (
    GenerationAttemptStart,
    GenerationExecutionMode,
    GenerationJob,
    GenerationTextCommit,
    OpeningSource,
    PresentationJob,
    TerminalDeliveryJob,
    TextSegment,
    TurnOutput,
    TurnOutputEvent,
)


class ChapterRepositoryError(RuntimeError):
    """Base class for persistence failures."""


class StaleGenerationClaim(ChapterRepositoryError):
    """A generation worker's lease or fencing token is no longer current."""


class StaleAssessmentClaim(ChapterRepositoryError):
    """An assessment worker no longer owns the current live lease."""


class UnknownRun(ChapterRepositoryError):
    """run_id does not exist (or is not owned by the requesting user)."""


class ConcurrentRunUpdate(ChapterRepositoryError):
    """chapter_runs.state_version or aggregate.assessed_through_turn CAS failed."""


class ConflictingAssessment(ChapterRepositoryError):
    """Same (run_id, turn_no, assessor_version) with a different payload."""


class OpenRunExists(ChapterRepositoryError):
    """The quest session already has an ACTIVE/RESOLVING run (partial unique index)."""


class ActivePlaythroughExists(ChapterRepositoryError):
    """The user already has an ACTIVE playthrough for this character."""


class GenerationInProgress(ChapterRepositoryError):
    """A different client message already has active generation work for this run."""

    retry_after_seconds = 1


class AssessmentBacklog(ChapterRepositoryError):
    """Starting another generation attempt would exceed the assessment backlog limit."""

    retry_after_seconds = 1


# How many of a run's assessments may still be pending when a new turn starts.
#
# The inline SSE design set this to 2 so a new turn is generated from a relationship
# state at most one turn stale. Live measurement showed users hit the limit on the 4th
# consecutive turn: an assessment takes ~3.5s (median) while a user reading a reply and
# typing a short answer comes back in about the same time, so a fast typist never lets
# the queue drain. 3 buys one more turn — enough for the common "short reply burst" —
# and caps staleness at two turns, which still keeps the next prompt's relationship
# state recent.
#
# This is a stopgap, not a fix. The queue drains at ~17 assessments/minute per worker
# (sequential provider calls), so a determined typist still reaches the limit; the
# client is expected to retry after `retry_after_seconds` with the same
# `client_message_id`. Raising this further trades settlement latency for typing
# comfort and should wait for the worker concurrency work in the scalability plan.
MAX_PENDING_ASSESSMENTS = 3


def _require_uuid(value: object, field_name: str) -> None:
    if not isinstance(value, UUID):
        raise TypeError(f"{field_name} must be a UUID")


class IdempotencyKeyReused(ChapterRepositoryError):
    """A client message id was reused with different normalized text."""


class TurnSuperseded(ChapterRepositoryError):
    """A failed attempt's reserved turn was overtaken by another committed turn."""


class OpeningWindowClosed(ChapterRepositoryError):
    """The run is no longer eligible to generate or retry a turn-0 opening."""


def validate_run_content_bundle(
    *,
    character_uid: UUID,
    chapter_uid: UUID,
    content: RunContentBundle,
) -> None:
    """Reject a bundle whose typed aggregates disagree with its immutable ref."""

    if (
        content.character.character_uid != character_uid
        or content.chapter.chapter_uid != chapter_uid
        or content.character.version_id != content.ref.character_version_id
        or content.chapter.version_id != content.ref.chapter_version_id
        or content.generation.version_id != content.ref.generation_profile_version_id
    ):
        raise ChapterRepositoryError("run content does not match the run identity")


@dataclass(frozen=True, slots=True)
class NewRun:
    run_id: str
    user_id: str
    quest_session_id: str
    new_quest_session: bool  # True → quest_sessions row도 INSERT
    character_uid: UUID
    chapter_uid: UUID
    meeting_context: str | None
    carryover_from_run_id: str | None
    content: RunContentBundle
    # 이 run의 음성 채널이 쓸 voice-service 보이스 세트("1-ai" 등). 매핑(캐릭터→성우)의
    # 정본은 플랫폼 api이고 chat-svc는 받은 값을 발송에 그대로 나른다. None이면 이 run의
    # 발화는 자막 폴백이다(구 run·매핑 미지정 캐릭터 호환).
    voice_set: str | None = None
    #: 캐릭터가 이 run에서 부를 사용자 이름. 정본은 플랫폼 회원 프로필이고
    #: 여기서는 받은 값을 pin만 한다. None 이면 기본 이름을 쓴다.
    user_display_name: str | None = None
    #: FREE_CHAT 챕터(자유 통화)가 시작할 때 고른 배경 키. 그 외 챕터는 언제나 None이다 —
    #: 배경은 챕터 계약이 아니라 이 run의 선택이므로 여기서 한 번 pin하고 바뀌지 않는다.
    background: str | None = None

    def __post_init__(self) -> None:
        _require_uuid(self.character_uid, "character_uid")
        _require_uuid(self.chapter_uid, "chapter_uid")


@dataclass(frozen=True, slots=True)
class PersistedRun:
    run_id: str
    user_id: str
    quest_session_id: str
    character_uid: UUID
    chapter_uid: UUID
    meeting_context: str | None
    carryover_from_run_id: str | None
    state_version: int  # chapter_runs 낙관 잠금 카운터
    # Pinned chapter prompt bundle's assessment version — ``None`` for a chapter
    # whose bundle has no assessment contract (a free chat never enqueues a job).
    assessor_version: str | None
    snapshot: ChapterSnapshot
    content: RunContentBundle
    started_at: datetime | None = None
    completed_at: datetime | None = None
    # NewRun.voice_set 그대로 — 워커가 load_run 한 번으로 음성 채널을 채울 때 쓴다.
    voice_set: str | None = None
    # NewRun.user_display_name 그대로 — 워커가 프롬프트를 조립할 때 쓴다.
    user_display_name: str | None = None
    # NewRun.background 그대로 — FREE_CHAT run의 배경 키, 그 외 챕터는 None이다.
    background: str | None = None


@dataclass(frozen=True, slots=True)
class AssessmentJob:
    run_id: str
    turn_no: int
    attempts: int
    claim_version: int


@dataclass(frozen=True, slots=True)
class PlaythroughSummary:
    playthrough_id: str
    character_uid: UUID
    content_release_id: str | None
    status: str
    created_at: datetime
    last_activity_at: datetime
    run_count: int
    latest_run_id: str | None
    latest_chapter_uid: UUID | None
    completed_at: datetime | None = None


class ChapterRunRepository(Protocol):
    """분할 런타임의 영속 포트.

    **쓰기 분할**: 두 경로는 잠금이 다르므로(assessment는 aggregate CAS, 전이는
    state_version CAS) 서로의 컬럼을 쓰면 어느 CAS도 그것을 막지 못한다. 그래서 소유
    컬럼을 나눈다 — `record_assessment`는 assessment 커서 상태만 쓴다(`turn_assessments`
    행, 이벤트 행, 자기 CAS 아래의 aggregate 행, `chapter_runs.assessed_through_turn`).
    status·current_turn_no·state_version은 건드리지 않는다. 전이 메서드(`commit_turn`/
    `begin_final`/`record_settlement`/`record_completion`)는 그 반대다 — aggregate 행을
    쓰지 않고, run 필드는 state_version CAS 아래에서 status·current_turn_no만 쓴다.
    `assessed_through_turn`은 언제나 `record_assessment`만 전진시킨다.
    """

    # --- 생성·조회 ---
    def create_run(self, new_run: NewRun, *, initial_snapshot: ChapterSnapshot) -> None: ...
    def load_run(self, run_id: str, *, user_id: str | None = None) -> PersistedRun: ...
    def list_runs(self, *, user_id: str, character_uid: UUID) -> tuple[PersistedRun, ...]: ...
    def list_playthroughs(
        self,
        *,
        user_id: str,
        limit: int,
        before: tuple[datetime, str] | None = None,
    ) -> tuple[PlaythroughSummary, ...]: ...
    def list_playthrough_runs(
        self, *, playthrough_id: str, user_id: str
    ) -> tuple[PersistedRun, ...]:
        """한 playthrough의 run 전부를 `(started_at, run_id)` 오름차순으로 돌려준다.

        호출자는 이 순서를 챕터 진행 순서로 읽는다(가장 최근 run은 마지막 원소다).
        정렬은 adapter의 계약이며 저장 순서나 dict 삽입 순서에 기대지 않는다.
        """
        ...
    def find_active_playthrough(
        self, *, user_id: str, character_uid: UUID
    ) -> PlaythroughSummary | None: ...
    def find_latest_completed_playthrough(
        self, *, user_id: str, character_uid: UUID
    ) -> PlaythroughSummary | None: ...
    def find_client_message_turn(self, run_id: str, client_message_id: str) -> int | None: ...

    # --- asynchronous turn output generation ---
    def enqueue_generation(
        self,
        run_id: str,
        client_message_id: str,
        user_text: str,
        *,
        tts_client_id: str | None = None,
    ) -> GenerationJob: ...
    def enqueue_generation_attempt(
        self,
        run_id: str,
        client_message_id: str,
        user_text: str,
        *,
        tts_client_id: str | None = None,
    ) -> GenerationAttemptStart: ...
    def generation_job_for_run(self, run_id: str) -> GenerationJob | None: ...
    def generation_job_for_message(
        self, run_id: str, client_message_id: str
    ) -> GenerationJob | None: ...
    def start_generation_attempt(
        self,
        run_id: str,
        client_message_id: str,
        user_text: str,
        *,
        execution_mode: GenerationExecutionMode,
        tts_client_id: str | None,
        lease_seconds: float,
    ) -> GenerationAttemptStart: ...
    def commit_generation_text(
        self,
        job_id: str,
        *,
        before: ChapterSnapshot,
        after: ChapterSnapshot,
        expected_state_version: int,
        claim_attempt: int,
        segments: tuple[TextSegment, ...],
    ) -> GenerationTextCommit: ...
    def opening_generation_job(self, run_id: str) -> GenerationJob | None: ...
    def enqueue_opening_attempt(
        self,
        run_id: str,
        client_message_id: str,
        *,
        tts_client_id: str | None = None,
    ) -> GenerationAttemptStart: ...
    def start_opening_attempt(
        self,
        run_id: str,
        client_message_id: str,
        *,
        execution_mode: GenerationExecutionMode,
        tts_client_id: str | None,
        lease_seconds: float,
    ) -> GenerationAttemptStart: ...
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
    ) -> GenerationTextCommit: ...
    def generation_terminal_event(
        self, job_id: str, *, claim_attempt: int
    ) -> TurnOutputEvent | None: ...
    def pending_assessment_count(self, run_id: str) -> int: ...
    def claim_generation_jobs(
        self, *, batch: int, lease_seconds: float
    ) -> tuple[GenerationJob, ...]: ...
    def renew_generation_lease(
        self, job_id: str, *, claim_attempt: int, lease_seconds: float
    ) -> GenerationJob: ...
    def complete_generation(
        self, job_id: str, output: TurnOutput, *, correlation_id: str, claim_attempt: int
    ) -> TurnOutputEvent: ...
    def project_generation_text(
        self,
        job_id: str,
        *,
        before: ChapterSnapshot,
        after: ChapterSnapshot,
        expected_state_version: int,
        claim_attempt: int,
        segments: tuple[TextSegment, ...],
    ) -> GenerationJob: ...
    def fail_generation(
        self,
        job_id: str,
        *,
        error_code: str,
        retryable: bool,
        message: str,
        claim_attempt: int,
    ) -> TurnOutputEvent: ...
    def recover_expired_generation_leases(self) -> int: ...
    def append_generation_event(
        self,
        job_id: str,
        event_type: str,
        payload: Mapping[str, object],
        *,
        claim_attempt: int,
    ) -> TurnOutputEvent: ...
    def generation_events_after(
        self, run_id: str, *, after_event_id: int
    ) -> tuple[TurnOutputEvent, ...]: ...
    def claim_presentation_jobs(
        self, *, batch: int, lease_seconds: float
    ) -> tuple[PresentationJob, ...]: ...
    def renew_presentation_lease(
        self, job_id: str, *, claim_version: int, lease_seconds: float
    ) -> PresentationJob: ...
    def complete_presentation(
        self, job_id: str, output: TurnOutput, *, claim_version: int
    ) -> tuple[TurnOutputEvent, ...]: ...
    def fail_presentation_job(
        self,
        job_id: str,
        *,
        claim_version: int,
        error_code: str,
        retry_delay_seconds: float | None,
    ) -> None: ...
    def recover_expired_presentation_leases(self) -> int: ...
    def claim_terminal_delivery_jobs(
        self, *, batch: int, lease_seconds: float
    ) -> tuple[TerminalDeliveryJob, ...]: ...
    def renew_terminal_delivery_lease(
        self, event_id: int, *, claim_version: int, lease_seconds: float
    ) -> TerminalDeliveryJob: ...
    def complete_terminal_delivery(self, event_id: int, *, claim_version: int) -> None: ...
    def fail_terminal_delivery_job(
        self,
        event_id: int,
        *,
        claim_version: int,
        error_code: str,
        retry_delay_seconds: float | None,
    ) -> None: ...
    def recover_expired_terminal_delivery_leases(self) -> int: ...

    # --- 상태 전이 (각각 원자 단위, before/after 스냅샷 차분을 adapter가 영속화) ---
    def commit_turn(
        self,
        run_id: str,
        *,
        expected_state_version: int,
        before: ChapterSnapshot,
        after: ChapterSnapshot,
        client_message_id: str | None,
        enqueue_assessment: bool,
    ) -> int: ...
    def record_assessment(
        self,
        run_id: str,
        *,
        turn_no: int,
        before: ChapterSnapshot,
        after: ChapterSnapshot,
    ) -> None: ...
    def begin_final(
        self,
        run_id: str,
        *,
        expected_state_version: int,
        before: ChapterSnapshot,
        after: ChapterSnapshot,
    ) -> int: ...
    def record_settlement(
        self,
        run_id: str,
        *,
        expected_state_version: int,
        before: ChapterSnapshot,
        after: ChapterSnapshot,
    ) -> int: ...
    # 종단 턴의 `dialogue_turns` 행은 완료 차분이 쓰므로, 그 행의 멱등 키도 여기서 받는다
    # (`commit_turn`은 일반 턴 전용) — 재전송된 proposal이 저장된 정산 결과를 되받는 근거.
    def record_completion(
        self,
        run_id: str,
        *,
        expected_state_version: int,
        before: ChapterSnapshot,
        after: ChapterSnapshot,
        client_message_id: str | None = None,
        complete_playthrough: bool = False,
    ) -> int: ...

    # --- assessment jobs (outbox) ---
    def claim_assessment_jobs(
        self, *, batch: int, lease_seconds: float
    ) -> tuple[AssessmentJob, ...]: ...
    def record_claimed_assessment(
        self,
        run_id: str,
        *,
        turn_no: int,
        before: ChapterSnapshot,
        after: ChapterSnapshot,
        claim_version: int,
    ) -> None: ...
    def fail_assessment_job(
        self,
        run_id: str,
        turn_no: int,
        *,
        retry_delay_seconds: float | None,
        claim_version: int,
    ) -> None: ...
    def recover_expired_leases(self) -> int: ...
    # (PENDING 건수, FAILED 건수, 최고 대기 초 | None). FAILED를 함께 돌려주는 이유는
    # 그 잡이 자기 run의 커서를 영원히 세워 두기 때문이다 — PENDING만 세면 좌초한 run이
    # 적체 0으로 보이고 운영자에게 아무 신호도 남지 않는다(§6.1).
    def pending_assessment_stats(self) -> tuple[int, int, float | None]: ...


__all__ = [
    "ActivePlaythroughExists",
    "AssessmentJob",
    "ChapterRepositoryError",
    "ChapterRunRepository",
    "ConcurrentRunUpdate",
    "ConflictingAssessment",
    "GenerationInProgress",
    "MAX_PENDING_ASSESSMENTS",
    "NewRun",
    "OpenRunExists",
    "OpeningWindowClosed",
    "PersistedRun",
    "PlaythroughSummary",
    "StaleAssessmentClaim",
    "StaleGenerationClaim",
    "UnknownRun",
]
