"""Persistence port for split chapter runs (spec §5/§6).

Transaction boundaries mirror spec §6: each method is one atomic unit.
Adapters own the mapping; domain objects never learn about rows.
"""

from __future__ import annotations

import math
import re
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

from relationship_quest_chat.domain.assessment.models import (
    SUPPORTED_TURN_ASSESSMENT_SCHEMA_VERSIONS,
    TurnAssessment,
)
from relationship_quest_chat.domain.chapter.models import ChapterStatus
from relationship_quest_chat.domain.chapter.snapshot import ChapterSnapshot
from relationship_quest_chat.domain.content.aggregates import (
    DEFAULT_CONTENT_LOCALE,
    AggregateVersionRef,
    RunContentBundle,
)
from relationship_quest_chat.domain.generation_result_read import MAX_CANONICAL_RESULTS
from relationship_quest_chat.domain.turn_output import (
    GENERATION_USER_TEXT_FINGERPRINT_PATTERN,
    GenerationAttemptDisposition,
    GenerationAttemptStart,
    GenerationExecutionMode,
    GenerationJob,
    GenerationResultSnapshot,
    GenerationStatus,
    GenerationTextCommit,
    OpeningSource,
    TextSegment,
    TurnOutputEvent,
)


@dataclass(slots=True)
class GenerationAdmissionReceipt:
    """Process-local evidence captured before the adapter commits admission.

    An accepted event ID distinguishes this transaction from another process's
    same-key attempt, even if commit succeeds but its acknowledgement is lost.
    Adapters must capture every newly started attempt before leaving the transaction.
    """

    started: GenerationAttemptStart | None = None

    def capture(self, started: GenerationAttemptStart) -> GenerationAttemptStart:
        if (
            started.disposition is GenerationAttemptDisposition.STARTED
            and started.accepted is not None
        ):
            self.started = started
        return started


@dataclass(frozen=True, slots=True)
class AdmissionPolicy:
    # These are a shadow validation profile, not a provider or production quota.
    mode: Literal["off", "shadow", "enforce"] = "shadow"
    global_limit: int = 200
    member_limit: int = 10
    enforce_members: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.mode not in {"off", "shadow", "enforce"}:
            raise ValueError("invalid admission mode")
        if (
            type(self.global_limit) is not int
            or type(self.member_limit) is not int
            or not 1 <= self.member_limit <= self.global_limit
        ):
            raise ValueError("admission limits must satisfy 1 <= member <= global")
        if len(set(self.enforce_members)) != len(self.enforce_members) or any(
            not x or len(x) > 128 for x in self.enforce_members
        ):
            raise ValueError("cohort members must be unique nonempty identifiers")
        if self.mode == "enforce" and not self.enforce_members:
            raise ValueError("enforcement requires an explicit cohort")

    def replaces_legacy(self, member: str) -> bool:
        return self.mode == "enforce" and member in self.enforce_members


def validate_audit(actor: str, reason: str) -> None:
    if not actor.strip() or len(actor) > 128 or not reason.strip() or len(reason) > 512:
        raise ValueError("actor and reason are required and must be bounded")


class ChapterRepositoryError(RuntimeError):
    """Base class for persistence failures."""


class CanonicalResultsUnavailable(ChapterRepositoryError):
    """One or more exact generation references are absent or not owned by the caller."""


class CanonicalResultsConflict(ChapterRepositoryError):
    """A referenced result exists but is not the exact requested READY result."""


class CanonicalResultsTooLarge(ChapterRepositoryError):
    """A canonical batch request or result exceeds its bounded byte/count contract."""


class CanonicalReadCapacityExceeded(ChapterRepositoryError):
    """The finite canonical-read executor cannot admit another caller."""

    retry_after_seconds = 1


class CanonicalReadDeadlineExceeded(ChapterRepositoryError):
    """The canonical read did not complete within its shared monotonic deadline."""


@dataclass(frozen=True, slots=True)
class GenerationReference:
    run_id: str
    client_message_id: str
    generation_job_id: str
    attempt: int
    terminal_event_id: int
    execution_mode: GenerationExecutionMode

    def __post_init__(self) -> None:
        for name in ("run_id", "client_message_id", "generation_job_id"):
            value = getattr(self, name)
            if not isinstance(value, str) or not 1 <= len(value) <= 128:
                raise ValueError(f"{name} must be a string of 1 to 128 characters")
        if type(self.attempt) is not int or not 1 <= self.attempt <= 2_147_483_647:
            raise ValueError("attempt must be a positive 32-bit integer")
        if (
            type(self.terminal_event_id) is not int
            or not 1 <= self.terminal_event_id <= 9_223_372_036_854_775_807
        ):
            raise ValueError("terminal_event_id must be a positive 64-bit integer")
        if not isinstance(self.execution_mode, GenerationExecutionMode):
            raise TypeError("execution_mode must be a GenerationExecutionMode")


@dataclass(frozen=True, slots=True)
class CanonicalGenerationResult:
    reference: GenerationReference
    body: Mapping[str, object]

    def __post_init__(self) -> None:
        if not isinstance(self.reference, GenerationReference):
            raise TypeError("reference must be a GenerationReference")
        if not isinstance(self.body, Mapping):
            raise TypeError("body must be a mapping")


def validate_canonical_generation_request(
    references: tuple[GenerationReference, ...],
    *,
    user_id: str,
    deadline_monotonic: float,
) -> None:
    """Apply the port's bounded input contract before adapter-specific work starts."""

    if type(references) is not tuple:
        raise TypeError("references must be a tuple")
    if not references:
        raise CanonicalResultsConflict("references must not be empty")
    if len(references) > MAX_CANONICAL_RESULTS:
        raise CanonicalResultsTooLarge("at most 20 references are allowed")
    if any(not isinstance(reference, GenerationReference) for reference in references):
        raise TypeError("every reference must be a GenerationReference")
    if len(set(references)) != len(references):
        raise CanonicalResultsConflict("duplicate references are not allowed")
    if not isinstance(user_id, str) or not 1 <= len(user_id) <= 128:
        raise CanonicalResultsConflict("user_id must be a bounded string")
    if (
        isinstance(deadline_monotonic, bool)
        or not isinstance(deadline_monotonic, (int, float))
        or not math.isfinite(deadline_monotonic)
        or deadline_monotonic <= time.monotonic()
    ):
        raise CanonicalReadDeadlineExceeded("canonical read deadline expired")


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


class RunLocaleSwitchBusy(ChapterRepositoryError):
    """The run still has generation or assessment work pinned to its current content.

    The assessment input fingerprint hashes the content version IDs, so a pin swap
    while a turn is unassessed would change that turn's immutable fingerprint.
    """

    retry_after_seconds = 1


class RunLocaleSwitchRejected(ChapterRepositoryError):
    """The run cannot change locale: not ACTIVE, or its pins moved since it was read."""


class OpenRunExists(ChapterRepositoryError):
    """This owner already has an ACTIVE/RESOLVING run for the character (partial unique)."""


class GenerationInProgress(ChapterRepositoryError):
    """A different client message already has active generation work for this run."""

    retry_after_seconds = 1


def validate_generation_target(target_attempt: int | None, existing: GenerationJob | None) -> None:
    """Validate an exact retry command; adapters repeat this under their admission lock.

    The current attempt may only be replayed. Only a known retryable failure can
    advance to the immediately following target. Omission retains legacy retry.
    """
    if target_attempt is None:
        return
    if type(target_attempt) is not int or target_attempt <= 0:
        raise ValueError("target_attempt must be a positive integer")
    if existing is None:
        allowed = target_attempt == 1
    else:
        allowed = target_attempt == existing.attempts or (
            target_attempt == existing.attempts + 1
            and existing.status is GenerationStatus.FAILED
            and existing.last_error_retryable is True
        )
    if not allowed:
        raise GenerationInProgress("generation target attempt does not match current state")



def validate_generation_fence(
    target_attempt: int,
    *,
    opening: bool,
    user_text_fingerprint: str | None,
) -> None:
    """Fence input shape; adapters call this before taking any lock.

    Platform API keeps only the message fingerprint, so a message fence names its
    message by fingerprint alone and an opening names none.
    """
    if type(target_attempt) is not int or target_attempt <= 0:
        raise ValueError("target_attempt must be a positive integer")
    if opening:
        if user_text_fingerprint is not None:
            raise ValueError("an opening fence names no user message")
        return
    if user_text_fingerprint is None or not re.fullmatch(
        GENERATION_USER_TEXT_FINGERPRINT_PATTERN, user_text_fingerprint
    ):
        raise ValueError("user_text_fingerprint must be 64 lowercase hex characters")


class AssessmentCapacityExceeded(ChapterRepositoryError):
    """New assessed work exceeds the durable fleet/member budget."""

    retry_after_seconds = 1


class AssessmentBacklog(ChapterRepositoryError):
    """Starting another generation attempt would exceed the assessment backlog limit."""

    retry_after_seconds = 1


# Temporary per-run backlog budget while the fleet-wide admission policy is pending.
# Count every committed assessment job beyond the public contiguous cursor, including
# failed gaps and durable DONE results awaiting projection. This is independent of
# provider concurrency and does not describe what ordinary writer prompts receive.
# Releasing the budget at inference DONE would let a stalled projector escape it.
MAX_PENDING_ASSESSMENTS = 3


def validate_lease_seconds(lease_seconds: float) -> float:
    """Return a normalized positive, finite lease duration."""

    duration = float(lease_seconds)
    if duration <= 0.0 or not math.isfinite(duration):
        raise ValueError("lease_seconds must be a positive finite number")
    return duration


def _require_uuid(value: object, field_name: str) -> None:
    if not isinstance(value, UUID):
        raise TypeError(f"{field_name} must be a UUID")


class IdempotencyKeyReused(ChapterRepositoryError):
    """A client message id was reused with different normalized text."""


class TurnSuperseded(ChapterRepositoryError):
    """The attempted turn was overtaken by another committed turn or run closure."""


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
    character_uid: UUID
    chapter_uid: UUID
    meeting_context: str | None
    carryover_from_run_id: str | None
    content: RunContentBundle
    # 이 run의 음성 채널이 쓸 voice-service 의 영구 Voice UUID. 매핑(캐릭터→Voice)의
    # 정본은 플랫폼 api이고 chat-svc는 받은 값을 발송에 그대로 나른다. None이면 이 run의
    # 발화는 자막 폴백이다(구 run·매핑 미지정 캐릭터 호환).
    voice_id: str | None = None
    #: 캐릭터가 이 run에서 부를 사용자 이름. 정본은 플랫폼 회원 프로필이고
    #: 여기서는 받은 값을 pin만 한다. None 이면 기본 이름을 쓴다.
    user_display_name: str | None = None
    #: FREE_CHAT 챕터(자유 통화)가 시작할 때 고른 배경 키. 그 외 챕터는 언제나 None이다 —
    #: 배경은 챕터 계약이 아니라 이 run의 선택이므로 여기서 한 번 pin하고 바뀌지 않는다.
    background: str | None = None
    #: 이 run이 pin한 콘텐츠 언어. 세션을 열 때 결정되어 run에 고정된다.
    locale: str = DEFAULT_CONTENT_LOCALE

    def __post_init__(self) -> None:
        _require_uuid(self.character_uid, "character_uid")
        _require_uuid(self.chapter_uid, "chapter_uid")


@dataclass(frozen=True, slots=True)
class PersistedRun:
    run_id: str
    user_id: str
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
    # NewRun.voice_id 그대로 — 워커가 load_run 한 번으로 음성 채널을 채울 때 쓴다.
    voice_id: str | None = None
    # NewRun.user_display_name 그대로 — 워커가 프롬프트를 조립할 때 쓴다.
    user_display_name: str | None = None
    # NewRun.background 그대로 — FREE_CHAT run의 배경 키, 그 외 챕터는 None이다.
    background: str | None = None
    # NewRun.locale 그대로 — 이 run이 pin한 콘텐츠 언어.
    locale: str = DEFAULT_CONTENT_LOCALE


@dataclass(frozen=True, slots=True)
class SessionCreationPlan:
    """Pure session decision evaluated against transaction-locked owner runs."""

    new_run: NewRun
    initial_snapshot: ChapterSnapshot
    completions: tuple[tuple[PersistedRun, ChapterSnapshot], ...] = ()
    # Metadata planner: (run ID, expected version, unchanged used turn count).
    scalar_free_completions: tuple[tuple[str, int, int], ...] = ()


SessionPlanner = Callable[[tuple[PersistedRun, ...]], SessionCreationPlan | PersistedRun]


@dataclass(frozen=True, slots=True)
class AssessmentJob:
    run_id: str
    turn_no: int
    attempts: int
    claim_version: int
    queue_age_seconds: float | None = None
    retry_elapsed_seconds: float = 0.0
    # 직전 시도의 실패 종류. 같은 공급자 400이 반복됐는지 가르는 데 쓴다(LLD-B 1.2).
    last_failure_kind: str | None = None


class AssessmentRecoveryRejected(ChapterRepositoryError):
    """Recovery does not match ownership, pinned input or an inactive attempt."""


@dataclass(frozen=True, slots=True)
class AssessmentRecoveryRequest:
    recovery_id: str
    run_id: str
    turn_no: int
    expected_claim_version: int
    user_id: str
    actor: str
    reason: str

    def __post_init__(self):
        for name, limit in [
            ("recovery_id", 128),
            ("run_id", 128),
            ("user_id", 128),
            ("actor", 256),
            ("reason", 1024),
        ]:
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip() or len(value) > limit:
                raise ValueError(f"{name} must be nonblank and at most {limit} characters")
        for name in ["turn_no", "expected_claim_version"]:
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                raise ValueError(f"{name} must be a positive integer")


@dataclass(frozen=True, slots=True)
class AssessmentRecoveryOutcome:
    recovery_id: str
    run_id: str
    turn_no: int
    action: str
    input_fingerprint: str


@dataclass(frozen=True, slots=True)
class AssessmentRecoveryAudit:
    request: AssessmentRecoveryRequest
    action: str
    input_fingerprint: str
    prior_attempts: int
    prior_failure_kind: str | None

    @property
    def outcome(self) -> AssessmentRecoveryOutcome:
        return AssessmentRecoveryOutcome(
            self.request.recovery_id,
            self.request.run_id,
            self.request.turn_no,
            self.action,
            self.input_fingerprint,
        )


def require_recoverable_run(persisted: PersistedRun, request: AssessmentRecoveryRequest) -> None:
    if persisted.user_id != request.user_id:
        raise AssessmentRecoveryRejected("run owner does not match recovery request")
    if persisted.snapshot.status not in {ChapterStatus.ACTIVE, ChapterStatus.RESOLVING}:
        raise AssessmentRecoveryRejected("run is not active or resolving")


_SHA256_HEX = re.compile(r"[0-9a-f]{64}", re.ASCII)


@dataclass(frozen=True, slots=True)
class StoredAssessmentResult:
    """Validated provider output and the immutable provenance used to produce it."""

    turn_no: int
    assessment: TurnAssessment
    assessor_version: str
    relationship_rule_set_version: str
    input_fingerprint: str
    content_ref: AggregateVersionRef


@dataclass(frozen=True, slots=True)
class AssessmentProjectionOutcome:
    run_id: str
    assessed_through_turn: int
    projected_turns: int
    pending_gap: bool
    # 연속으로 순서가 비어 반영하지 못한 횟수와 그 gap이 이어진 초. gap이 없으면 0과 None.
    gap_streak: int = 0
    gap_seconds: float | None = None
    # 이번 반영이 정체 경고 시각(`gap_alerted_at`)을 새로 찍었다. 같은 run에서 경고를
    # 1시간에 한 번만 내도록 저장소가 같은 transaction에서 정한다.
    gap_alert: bool = False


# 반영 gap 백오프와 정체 경고(LLD-B 3장). 저장소 두 구현이 같은 값을 쓴다.
PROJECTION_GAP_MAX_DELAY_SECONDS = 60.0
PROJECTION_GAP_ALERT_AFTER_SECONDS = 1800.0
PROJECTION_GAP_ALERT_INTERVAL_SECONDS = 3600.0


def projection_gap_delay_seconds(previous_streak: int) -> float:
    """gap이 이어진 횟수(이번 gap 직전 값)로 다음 반영 시도까지의 초를 정한다: 1, 2, 4 … 60."""

    return min(PROJECTION_GAP_MAX_DELAY_SECONDS, float(2 ** min(max(0, previous_streak), 6)))


@dataclass(frozen=True, slots=True)
class AssessmentGapObservation:
    """한 run의 반영 gap과 빠진 턴의 평가 작업 상태를 DB 시계 기준으로 읽은 값."""

    gap_since: datetime | None
    missing_job_status: str | None
    missing_job_retry_started_at: datetime | None
    observed_at: datetime


class AssessmentProjector(Protocol):
    """Pure callback run by a repository inside its projection transaction."""

    def __call__(
        self,
        persisted: PersistedRun,
        results: tuple[StoredAssessmentResult, ...],
    ) -> ChapterSnapshot: ...


def validate_stored_assessment_result(
    persisted: PersistedRun,
    result: StoredAssessmentResult,
) -> None:
    if not isinstance(result, StoredAssessmentResult):
        raise ChapterRepositoryError("stored assessment result has an unsupported type")
    validate_assessment_result_contract(
        result=result,
        character_uid=persisted.character_uid,
        chapter_uid=persisted.chapter_uid,
        content=persisted.content,
        assessor_version=persisted.assessor_version,
        has_dialogue=any(
            turn.turn_no == result.turn_no for turn in persisted.snapshot.dialogue_turns
        ),
    )


def validate_assessment_result_contract(
    *,
    result: StoredAssessmentResult,
    character_uid: UUID,
    chapter_uid: UUID,
    content: RunContentBundle,
    assessor_version: str | None,
    has_dialogue: bool,
) -> None:
    """Reject a raw result that cannot belong to this immutable run contract."""

    if not isinstance(result, StoredAssessmentResult):
        raise ChapterRepositoryError("stored assessment result has an unsupported type")
    if isinstance(result.turn_no, bool) or not isinstance(result.turn_no, int):
        raise ChapterRepositoryError("stored assessment result turn must be an integer")
    if result.turn_no <= 0 or not has_dialogue:
        raise ChapterRepositoryError("stored assessment result has no committed dialogue turn")
    if not isinstance(result.assessment, TurnAssessment):
        raise ChapterRepositoryError("stored assessment result has an unsupported assessment")
    if result.assessment.schema_version not in SUPPORTED_TURN_ASSESSMENT_SCHEMA_VERSIONS:
        raise ChapterRepositoryError(
            "stored assessment result has an unsupported assessment schema"
        )
    if (
        not isinstance(result.input_fingerprint, str)
        or _SHA256_HEX.fullmatch(result.input_fingerprint) is None
    ):
        raise ChapterRepositoryError(
            "stored assessment result fingerprint must be lowercase sha256"
        )
    if not isinstance(result.content_ref, AggregateVersionRef):
        raise ChapterRepositoryError(
            "stored assessment result has an unsupported content reference"
        )

    validate_run_content_bundle(
        character_uid=character_uid,
        chapter_uid=chapter_uid,
        content=content,
    )
    assessment_pin = content.chapter.prompt_bundle.assessment
    if assessment_pin is None or assessor_version is None:
        raise ChapterRepositoryError("run has no assessment contract")
    if assessor_version != assessment_pin.prompt_version:
        raise ChapterRepositoryError("run assessor pin differs from immutable content")
    if assessment_pin.response_schema_version not in SUPPORTED_TURN_ASSESSMENT_SCHEMA_VERSIONS:
        raise ChapterRepositoryError("run pins an unsupported assessment schema")

    conflicts: list[str] = []
    if result.assessor_version != assessor_version:
        conflicts.append("assessor version")
    if result.relationship_rule_set_version != assessment_pin.relationship_rule_set_version:
        conflicts.append("relationship rule set version")
    if result.content_ref != content.ref:
        conflicts.append("content reference")
    if conflicts:
        raise ConflictingAssessment(
            "stored assessment result conflicts with run " + ", ".join(conflicts)
        )


class ChapterRunRepository(Protocol):
    """분할 런타임의 영속 포트.

    **쓰기 분할**: assessment는 aggregate를 보호하고 전이는 state_version CAS를
    사용하므로 서로의 소유 컬럼을 쓰지 않는다. assessment projection은 커서 상태만
    쓴다(`turn_assessments`
    행, 이벤트 행, 자기 CAS 아래의 aggregate 행, `chapter_runs.assessed_through_turn`).
    status·current_turn_no·state_version은 건드리지 않는다. 전이 메서드(`commit_turn`/
    `begin_final`/`record_settlement`/`record_completion`)는 그 반대다 — aggregate 행을
    쓰지 않고, run 필드는 state_version CAS 아래에서 status·current_turn_no만 쓴다.
    `assessed_through_turn`은 assessment projection만 전진시킨다. 새 raw 결과 저장은
    inference DONE과 projection 요청만 기록하고 aggregate나 공개 커서를 바꾸지 않는다.
    """

    # --- 생성·조회 ---
    def create_session(
        self,
        *,
        user_id: str,
        character_uid: UUID,
        chapter_uid: UUID,
        run_id: str,
        planner: SessionPlanner,
    ) -> PersistedRun:
        """Serialize this owner and recheck run_id before any side effects.

        The planner is pure: no provider, repository or other external I/O. It may
        resume an owner run or plan FREE_CHAT completions and one insert. All reads,
        completions, lineage and content insertion use one transaction/connection;
        failure rolls back everything. An existing exact key, even completed, wins.
        """
        ...

    def create_run(self, new_run: NewRun, *, initial_snapshot: ChapterSnapshot) -> None: ...
    def load_run(self, run_id: str, *, user_id: str | None = None) -> PersistedRun: ...
    def require_run_owner(self, run_id: str, *, user_id: str) -> None:
        """Hide unknown and foreign-owned runs without hydrating run content or history."""
        ...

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
        """Re-pin an ACTIVE run to another locale copy of the same release chapter.

        One transaction swaps `chapter_runs.locale`/`voice_id` and the run content
        snapshot's version IDs. History, turns, aggregate and opening stay as they
        are. Raises `RunLocaleSwitchBusy` while generation or assessment work is
        unfinished and `RunLocaleSwitchRejected` when the run is not ACTIVE or its
        pins are no longer `expected_ref`.
        """
        ...

    def list_runs(self, *, user_id: str, character_uid: UUID) -> tuple[PersistedRun, ...]:
        """이 소유자가 이 캐릭터로 연 run 전부를 `(started_at, run_id)` 오름차순으로.

        정렬은 adapter 의 계약이며 저장 순서나 dict 삽입 순서에 기대지 않는다. 호출자가
        이 순서를 진행 순서로 읽기 때문이다 — session planner는 마지막 전사를 사슬의
        앞칸으로 삼고, `_predecessor_archives`는 뒤에서부터 최신 PASS를 찾는다.
        """
        ...

    def find_client_message_turn(self, run_id: str, client_message_id: str) -> int | None: ...

    # --- asynchronous turn output generation ---
    def require_generation_eligible(self, run_id: str) -> None:
        """Check current ACTIVE status without loading history; admission rechecks under lock."""
        ...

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
    def generation_result_for_message(
        self,
        run_id: str,
        client_message_id: str,
        *,
        user_id: str | None = None,
    ) -> GenerationResultSnapshot | None: ...
    def canonical_generation_results(
        self,
        references: tuple[GenerationReference, ...],
        *,
        user_id: str,
        deadline_monotonic: float,
    ) -> tuple[CanonicalGenerationResult, ...]:
        """Return all exact READY results in input order, or raise a typed error."""
        ...

    def confirm_generation_admission(self, receipt: GenerationAdmissionReceipt) -> bool:
        """Wait for the admission transaction, then confirm its exact accepted event."""
        ...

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
    ) -> GenerationAttemptStart: ...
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
        """Settle that `target_attempt` of this message ends without being admitted.

        One transaction, admission's lock order (job, then run). A message turn names
        its text by `user_text_fingerprint`; an `opening` names none. Returns None for
        an unknown or foreign run, and for a closed run that has no job. Otherwise:

        - job attempts >= target: nothing changes (that attempt was admitted).
        - run not ACTIVE: nothing changes (closed-run retirement owns it).
        - FAILED, retryable, target == attempts + 1: that attempt is recorded as
          `accepted` then `failed` with retryable `GENERATION_NOT_ADMITTED`.
        - no job and target == 1: a new job holding only that failed attempt
          (turn number as admission would give it, `user_text == ""`; the next
          admitted attempt fills the text).
        - anything else: `GenerationInProgress`. A different message under the same
          id, or a message/opening mismatch, is `IdempotencyKeyReused`.

        A later admission of the fenced attempt only replays it; the next attempt
        is admitted normally.
        """
        ...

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
        receipt: GenerationAdmissionReceipt | None = None,
        target_attempt: int | None = None,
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
    def rebind_opening_line(self, job_id: str, tts_client_id: str) -> None:
        """준비된(READY) 첫 마디 잡의 회선을 새 `tts_client_id` 로 갈아 끼운다.

        다음 통화가 같은 run 의 첫 마디를 다시 열 때 그 회선으로 발화를 다시 보내기 위해서다.
        """
        ...
    def assessment_admission_replaces_legacy(self, run_id: str) -> bool:
        """Whether the durable policy replaces run3 for this explicit cohort."""
        ...

    def pending_assessment_count(self, run_id: str) -> int: ...
    def claim_generation_jobs(
        self, *, batch: int, lease_seconds: float
    ) -> tuple[GenerationJob, ...]: ...
    def renew_generation_lease(
        self, job_id: str, *, claim_attempt: int, lease_seconds: float
    ) -> GenerationJob: ...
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
    def recover_expired_generation_leases(self, *, batch: int = 100) -> int: ...
    def recover_expired_inline_generation_leases(
        self,
        run_id: str | None = None,
        *,
        batch: int = 100,
    ) -> int:
        """Fail a bounded batch of expired inline attempts in separate transactions.

        Omit run_id for fleet reconciliation; retain it for existing per-run callers.
        Committed turns and assessment data are always preserved.
        """
        ...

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
    def publish_assessment_ready(
        self, run_id: str, *, turn_no: int, payload: Mapping[str, object]
    ) -> TurnOutputEvent | None:
        """그 턴의 generation job에 assessment_ready durable event를 한 번만 붙인다.

        같은 턴의 assessment_ready가 이미 있으면 아무것도 쓰지 않고 None을 돌려준다 —
        투영은 재시도되는 sweep이므로 한 턴이 두 번 발행되면 앱이 같은 칩을 두 번 본다.
        payload에 attempt를 넣지 않는 것도 계약이다: generation_events_after의 재생
        필터가 attempt IS NULL인 행을 언제나 통과시켜야 나중 재시도가 칩을 지우지 않는다.
        """
        ...
    def publish_assessment_run_event(self, run_id: str, *, turn_no: int) -> None:
        """Publish the stored SSE chip to the durable run-events feed once per turn.

        A missing chip is a no-op. In-memory storage has no cross-service feed.
        """
        ...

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
    # 사용자가 챕터 도전을 중간에 떠났다. 정산하지 않고 닫는다 — 대화가 모자란 판을
    # 강제로 판정하면 언제나 FAIL 이 되어, 앱이 약속한 "없던 일"과 어긋난다.
    def abandon_run(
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
    ) -> int: ...

    # --- assessment jobs (outbox) ---
    def claim_assessment_jobs(
        self, *, batch: int, lease_seconds: float
    ) -> tuple[AssessmentJob, ...]: ...
    def pin_claimed_assessment_input(
        self,
        run_id: str,
        turn_no: int,
        *,
        claim_version: int,
        input_fingerprint: str,
    ) -> None:
        """Fence and retain the first provider input; reject any later input drift."""
        ...

    def renew_assessment_lease(
        self, run_id: str, turn_no: int, *, claim_version: int, lease_seconds: float
    ) -> bool: ...
    def record_claimed_assessment(
        self,
        run_id: str,
        *,
        turn_no: int,
        before: ChapterSnapshot,
        after: ChapterSnapshot,
        claim_version: int,
    ) -> None: ...
    def store_claimed_assessment_result(
        self, run_id: str, *, result: StoredAssessmentResult, claim_version: int
    ) -> bool:
        """Atomically retain a validated result, finish inference and request projection.

        An exact retry from the accepted claim returns False. Other claim versions
        remain fenced, including after completion. No aggregate cursor changes here.
        """
        ...

    def pending_assessment_projection_runs(self, *, batch: int) -> tuple[str, ...]:
        """Return a bounded list of due dirty runs, including unresolved result gaps."""
        ...

    def project_assessment_results(
        self,
        run_id: str,
        *,
        projector: AssessmentProjector,
        retry_delay_seconds: float = 1.0,
        gap_backoff: bool = False,
    ) -> AssessmentProjectionOutcome | None:
        """Project under durable serialization; atomically advance state and cursors.

        Skip locked/clean/not-due work. Gaps and callback failures retain dirty work
        with a retry timestamp. The callback must be pure and perform no external I/O.
        Gap bookkeeping (`gap_streak`, `gap_since`) is always kept. With
        `gap_backoff`, a gap waits `projection_gap_delay_seconds` instead of the plain
        retry delay and the stuck alert is decided under the same row lock.
        """
        ...

    def read_assessment_gap(self, run_id: str, *, missing_turn: int) -> AssessmentGapObservation:
        """Read projection gap bookkeeping and the missing turn's inference job, no locks."""
        ...

    def recover_assessment(
        self,
        request: AssessmentRecoveryRequest,
        *,
        input_fingerprint: str,
    ) -> AssessmentRecoveryOutcome:
        """Atomically reuse raw or requeue FAILED inference with an idempotent audit."""
        ...

    def assessment_recovery_history(
        self,
        run_id: str,
        turn_no: int,
    ) -> tuple[AssessmentRecoveryAudit, ...]: ...

    def fail_assessment_job(
        self,
        run_id: str,
        turn_no: int,
        *,
        retry_delay_seconds: float | None,
        claim_version: int,
        failure_kind: str = "unknown",
        failure_retryable: bool = False,
    ) -> None: ...
    def recover_expired_leases(self) -> int: ...
    # (PENDING 건수, FAILED 건수, 최고 대기 초 | None). FAILED를 함께 돌려주는 이유는
    # 그 잡이 자기 run의 커서를 영원히 세워 두기 때문이다 — PENDING만 세면 좌초한 run이
    # 적체 0으로 보이고 운영자에게 아무 신호도 남지 않는다(§6.1).
    def pending_assessment_stats(self) -> tuple[int, int, float | None]: ...


__all__ = [
    "AssessmentRecoveryAudit",
    "AssessmentRecoveryOutcome",
    "AssessmentRecoveryRejected",
    "AssessmentRecoveryRequest",
    "require_recoverable_run",
    "AssessmentGapObservation",
    "AssessmentProjectionOutcome",
    "AssessmentProjector",
    "PROJECTION_GAP_ALERT_AFTER_SECONDS",
    "PROJECTION_GAP_ALERT_INTERVAL_SECONDS",
    "PROJECTION_GAP_MAX_DELAY_SECONDS",
    "projection_gap_delay_seconds",
    "StoredAssessmentResult",
    "validate_stored_assessment_result",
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
    "RunLocaleSwitchBusy",
    "RunLocaleSwitchRejected",
    "SessionCreationPlan",
    "SessionPlanner",
    "StaleAssessmentClaim",
    "StaleGenerationClaim",
    "UnknownRun",
    "validate_lease_seconds",
]
