"""Bounded assessment inference with durable, independently retried projection.

Inference stores a validated immutable result, completes its leased job and requests
projection in one transaction. A separate bounded executor polls durable per-run
projection work. The provider is never called by projection or its recovery path.

FAILED inference retains a gap; settlement still waits for the contiguous assessed
cursor. Results committed before a process exits survive independently of any local
notification. Old direct assessment methods remain repository compatibility APIs.
"""

from __future__ import annotations

import asyncio
import logging
import math
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from relationship_quest_chat.application.assessment_fingerprint import assessment_input_fingerprint
from relationship_quest_chat.application.assessment_input import (
    build_assessment_prompt_input,
    lineage_archives_for,
)
from relationship_quest_chat.application.chapter_generation import (
    ChapterModelPipeline,
    SplitOutputInvalidAfterRepair,
)
from relationship_quest_chat.application.chapter_runtime import (
    ChapterRuntimeViolation,
)
from relationship_quest_chat.application.errors import ContentReleaseInvalid
from relationship_quest_chat.application.pipeline import PipelineFactory
from relationship_quest_chat.application.pipeline_cache import LruCache
from relationship_quest_chat.application.run_support import assessment_ready_payload
from relationship_quest_chat.assessment_worker.failure_policy import (
    AssessmentRetryBudgetExpired,
    AssessmentRetryPolicy,
)
from relationship_quest_chat.assessment_worker.jev_affinity import fallback_points, score_turn
from relationship_quest_chat.assessment_worker.projector import project_assessment_results
from relationship_quest_chat.assessment_worker.scheduler import AssessmentScheduler
from relationship_quest_chat.domain.chapter.models import ChapterStatus, MeetingContext
from relationship_quest_chat.domain.chapter.transcript import ChapterDialogueArchive
from relationship_quest_chat.operations.events import (
    emit_operational_event,
    provider_failure_kind,
)
from relationship_quest_chat.ports.author import AuthorClientError
from relationship_quest_chat.ports.chapter_run_repository import (
    AssessmentJob,
    AssessmentProjectionOutcome,
    ChapterRepositoryError,
    ChapterRunRepository,
    ConflictingAssessment,
    PersistedRun,
    StaleAssessmentClaim,
    StoredAssessmentResult,
    UnknownRun,
    validate_run_content_bundle,
)

if TYPE_CHECKING:
    from relationship_quest_chat.config import RuntimeSettings

LOGGER = logging.getLogger("relationship_quest_chat.assessment_worker")

# A lost commit response can be retried with the same validated value and claim.
# The durable repository decides whether the first attempt committed. These bounded
# storage retries do not spend another provider request or release the live slot.
MAX_RESULT_STORE_ATTEMPTS = 3

# `run_forever`가 유휴일 때 대기 적체를 남기는 주기(§6.1의 "PENDING 잡 최고 대기 시간").
STATS_LOG_INTERVAL_SECONDS = 60.0

# 공급자 400(invalid_request) 한 번 뒤 다시 시도하기까지의 초(LLD-B 1.2).
INVALID_REQUEST_RETRY_SECONDS = 60.0

# gap 백오프가 켜졌을 때 진척 없는 반영의 `assessment.projected`는 첫 gap과 이 횟수마다만 남긴다.
PROJECTION_GAP_EVENT_EVERY = 60


@dataclass(frozen=True, slots=True)
class WorkerConfig:
    """한 워커 프로세스의 손잡이 전부.

    `batch_size`는 claim 크기와 run_once의 총 처리 상한이다. `max_in_flight`는
    run과 무관하게 실제 실행 중인 작업의 상한이며, lease 갱신은 별도 자원을 쓴다.
    """

    poll_interval_seconds: float = 0.5
    batch_size: int = 4
    max_in_flight: int = 4
    lease_seconds: float = 120.0
    max_attempts: int = 3
    backoff_base_seconds: float = 2.0  # retry n → base * 2**(n-1)
    backoff_max_seconds: float = 60.0
    retry_budget_seconds: float = 300.0
    chip_run_events_publish: bool = False
    # None이면 공급자 400을 첫 실패에서 확정한다(기존 동작).
    invalid_request_retry_seconds: float | None = None
    projection_gap_backoff: bool = False

    def __post_init__(self) -> None:
        for name in ("batch_size", "max_in_flight", "max_attempts"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                raise ValueError(f"{name} must be a positive integer")
        for name in (
            "poll_interval_seconds",
            "lease_seconds",
            "backoff_max_seconds",
            "retry_budget_seconds",
        ):
            value = getattr(self, name)
            if isinstance(value, bool) or not math.isfinite(value) or value <= 0:
                raise ValueError(f"{name} must be positive and finite")
        if not math.isfinite(self.backoff_base_seconds) or self.backoff_base_seconds < 0:
            raise ValueError("backoff_base_seconds must be non-negative and finite")
        retry = self.invalid_request_retry_seconds
        if retry is not None and (
            isinstance(retry, bool) or not math.isfinite(retry) or retry <= 0
        ):
            raise ValueError("invalid_request_retry_seconds must be positive and finite")

    @classmethod
    def from_settings(cls, settings: RuntimeSettings) -> WorkerConfig:
        """Map the process configuration into the worker's immutable knobs."""

        return cls(
            poll_interval_seconds=settings.worker_poll_seconds,
            batch_size=settings.assessment_batch_size,
            max_in_flight=settings.assessment_max_in_flight,
            lease_seconds=settings.worker_lease_seconds,
            max_attempts=settings.worker_max_attempts,
            backoff_base_seconds=settings.worker_backoff_base_seconds,
            backoff_max_seconds=settings.assessment_backoff_max_seconds,
            retry_budget_seconds=settings.assessment_retry_budget_seconds,
            chip_run_events_publish=settings.chip_run_events_publish,
            invalid_request_retry_seconds=(
                INVALID_REQUEST_RETRY_SECONDS
                if settings.assessment_invalid_request_retry_enabled
                else None
            ),
            projection_gap_backoff=settings.assessment_projection_gap_backoff_enabled,
        )


class AssessmentWorker:
    """`assessment_jobs`를 비우는 폴링 워커.

    상태를 들고 있지 않다(파이프라인 캐시만 프로세스-로컬). 어떻게 죽여도 안전하다 —
    graceful이면 진행분만 끝내고 나가고, 강제 종료면 lease 스윕이 회수한다.
    """

    def __init__(
        self,
        *,
        repository: ChapterRunRepository,
        pipeline_factory: PipelineFactory,
        # B008 is a false positive for a frozen dataclass: the default is an immutable
        # value, not per-call mutable state, and every worker shares it harmlessly.
        config: WorkerConfig = WorkerConfig(),  # noqa: B008
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._repository = repository
        self._pipeline_factory = pipeline_factory
        self._config = config
        self._clock = clock
        self._pipelines: LruCache[tuple[object, ...], ChapterModelPipeline] = LruCache()
        self._last_stats_log = 0.0
        self._last_heartbeat = 0.0
        self._heartbeat_state_lock = threading.Lock()
        self._in_flight = 0
        self._provider_in_flight = 0
        self._pipeline_lock = threading.Lock()
        self._claims: dict[AssessmentJob, threading.Event] = {}

    # -- 루프 --------------------------------------------------------------

    def _scheduler(self) -> AssessmentScheduler:
        return AssessmentScheduler(
            repository=self._repository,
            config=self._config,
            process=self._process_with_claim,
            heartbeat=self._scheduler_heartbeat,
            backlog=self._log_backlog,
            stats_interval=STATS_LOG_INTERVAL_SECONDS,
            project=self._project_batch,
            reconcile=self._reconcile_inline_attempts,
        )

    def run_once(self) -> int:
        """빈 슬롯을 채우며 최대 batch_size개를 처리하고 claim 수를 반환한다."""
        return asyncio.run(self._run_once())

    async def _run_once(self) -> int:
        return await self._scheduler().run(
            stop=threading.Event(),
            limit=self._config.batch_size,
        )

    def run_forever(self, *, stop: threading.Event) -> None:
        """새 claim을 중단한 뒤 실행 중인 호출과 lease 갱신을 함께 drain한다.

        SDK 스레드는 안전하게 강제 취소할 수 없다. 종료 기한은 프로세스 감독자가
        집행하고, 강제 종료된 작업은 DB lease 만료 뒤 다른 worker가 회수한다.
        """
        LOGGER.info("assessment-worker started (max_in_flight=%d)", self._config.max_in_flight)
        emit_operational_event(LOGGER, "worker.started", role="assessment", inFlight=0)
        self._emit_worker_heartbeat(force=True)
        try:
            asyncio.run(self._scheduler().run(stop=stop, limit=None))
        finally:
            LOGGER.info("assessment-worker stopped")
            emit_operational_event(LOGGER, "worker.stopped", role="assessment", inFlight=0)

    def _scheduler_heartbeat(self, in_flight: int) -> None:
        with self._heartbeat_state_lock:
            self._in_flight = in_flight
        self._emit_worker_heartbeat()

    def _process_with_claim(self, job: AssessmentJob, lost: threading.Event) -> None:
        with self._heartbeat_state_lock:
            self._claims[job] = lost
        try:
            self._process(job)
        finally:
            with self._heartbeat_state_lock:
                self._claims.pop(job, None)

    def _claim_lost(self, job: AssessmentJob) -> bool:
        with self._heartbeat_state_lock:
            lost = self._claims.get(job)
        if lost is None or not lost.is_set():
            return False
        emit_operational_event(
            LOGGER,
            "assessment.lease_lost",
            role="assessment",
            runId=job.run_id,
            turnNo=job.turn_no,
        )
        return True

    # -- 잡 처리 -----------------------------------------------------------

    def _process(self, job: AssessmentJob) -> None:
        started = time.monotonic()
        if job.retry_elapsed_seconds >= self._config.retry_budget_seconds:
            self._fail(job, retry_delay_seconds=None, failure_kind="retry_budget")
            return
        fields = (
            {}
            if job.queue_age_seconds is None
            else {
                "jobAgeMs": min(31_536_000_000, max(0, round(job.queue_age_seconds * 1000))),
            }
        )
        emit_operational_event(
            LOGGER,
            "assessment.started",
            role="assessment",
            runId=job.run_id,
            turnNo=job.turn_no,
            **fields,
        )
        if self._claim_lost(job):
            return
        try:
            persisted = self._repository.load_run(job.run_id)
        except UnknownRun:
            # 잡은 FK로 run에 묶여 있으므로 정상 경로에서는 불가능하다. 재시도해도 같은
            # 결과이므로 조용히 반복하지 않고 FAILED로 남긴다.
            LOGGER.error("assessment job references an unknown run: %s", job.run_id)
            self._fail(job, retry_delay_seconds=None)
            return
        except (ContentReleaseInvalid, ChapterRepositoryError):
            LOGGER.error("assessment job has corrupt pinned content: %s", job.run_id)
            self._fail(job, retry_delay_seconds=None, failure_kind="content_pin")
            return

        load_ms = min(86_400_000, max(0, round((time.monotonic() - started) * 1000)))
        if self._claim_lost(job):
            return
        if (
            job.retry_elapsed_seconds + time.monotonic() - started
            >= self._config.retry_budget_seconds
        ):
            self._fail(job, retry_delay_seconds=None, failure_kind="retry_budget")
            return
        if persisted.snapshot.status is ChapterStatus.ABANDONED:
            # Abandoned runs already ended with a terminal failure in the old
            # runtime writer. Detect this before spending a provider request.
            self._fail(job, retry_delay_seconds=None, failure_kind="permanent")
            return
        try:
            result = self._assess(
                persisted,
                job.turn_no,
                job=job,
                deadline=started + self._config.retry_budget_seconds - job.retry_elapsed_seconds,
            )
        except ContentReleaseInvalid:
            LOGGER.error("assessment job has corrupt pinned content: %s", job.run_id)
            self._fail(job, retry_delay_seconds=None, failure_kind="content_pin")
            return
        except StaleAssessmentClaim:
            return
        except AssessmentRetryBudgetExpired:
            self._fail(job, retry_delay_seconds=None, failure_kind="retry_budget")
            return
        except (SplitOutputInvalidAfterRepair, AuthorClientError) as exc:
            # Typed permanent errors stop immediately; validation and transient
            # provider failures use the same bounded retry epoch.
            self._backoff_or_fail(job, exc, processing_seconds=time.monotonic() - started)
            return
        except Exception as exc:  # noqa: BLE001 - 잡 하나의 사고가 루프를 멈추지 않는다
            # 예기치 못한 실패는 같은 정책으로 다루되 traceback을 남긴다 — 알려진 클래스가
            # 아니라는 사실 자체가 조사 대상이다.
            LOGGER.exception("unexpected failure assessing %s turn %d", job.run_id, job.turn_no)
            self._backoff_or_fail(job, exc, processing_seconds=time.monotonic() - started)
            return

        if self._claim_lost(job):
            return
        persist_started = time.monotonic()
        try:
            self._store_result(job, result)
        except StaleAssessmentClaim:
            LOGGER.warning(
                "assessment lease lost while recording %s turn %d (claim version %d)",
                job.run_id,
                job.turn_no,
                job.claim_version,
            )
            return
        except ConflictingAssessment as exc:
            # 같은 (run, turn, assessor_version)에 다른 payload가 이미 있다. 멱등 키가
            # 충돌한 것이므로 다시 불러도 통과할 수 없다.
            LOGGER.error("conflicting assessment for %s turn %d: %s", job.run_id, job.turn_no, exc)
            self._fail(job, retry_delay_seconds=None, failure_kind="persistence")
            return
        except ContentReleaseInvalid:
            self._fail(job, retry_delay_seconds=None, failure_kind="content_pin")
            return
        except ChapterRuntimeViolation as exc:
            # 런타임이 이 제출을 거부했다(완료된 챕터, 없는 턴 등). 상태에서 오는 거부라
            # 재시도가 바꿀 수 없다.
            LOGGER.error(
                "runtime rejected assessment for %s turn %d: %s",
                job.run_id,
                job.turn_no,
                exc,
            )
            self._fail(job, retry_delay_seconds=None)
            return
        except UnknownRun:
            LOGGER.error("run disappeared while assessing %s turn %d", job.run_id, job.turn_no)
            self._fail(job, retry_delay_seconds=None)
            return
        except Exception:  # noqa: BLE001
            # Exhausted persistence is explicit recovery work. Never automatically
            # replay a provider to repair storage; a committed DONE remains fenced.
            LOGGER.exception("unexpected failure recording %s turn %d", job.run_id, job.turn_no)
            self._fail(job, retry_delay_seconds=None, failure_kind="persistence")
            return

        LOGGER.info(
            "assessed %s turn %d in %.2fs (attempt %d)",
            job.run_id,
            job.turn_no,
            time.monotonic() - started,
            job.attempts + 1,
        )
        emit_operational_event(
            LOGGER,
            "assessment.completed",
            role="assessment",
            runId=job.run_id,
            latencyMs=min(86_400_000, max(0, round((time.monotonic() - started) * 1000))),
            turnNo=job.turn_no,
            loadLatencyMs=load_ms,
            persistLatencyMs=min(
                86_400_000, max(0, round((time.monotonic() - persist_started) * 1000))
            ),
        )

    def _store_result(self, job: AssessmentJob, result: StoredAssessmentResult) -> None:
        for attempt in range(MAX_RESULT_STORE_ATTEMPTS):
            if self._claim_lost(job):
                raise StaleAssessmentClaim("assessment lease renewal was lost")
            try:
                self._repository.store_claimed_assessment_result(
                    job.run_id, result=result, claim_version=job.claim_version
                )
                return
            except (
                StaleAssessmentClaim,
                ConflictingAssessment,
                UnknownRun,
                ChapterRuntimeViolation,
                ContentReleaseInvalid,
            ):
                raise
            except Exception:
                if attempt + 1 == MAX_RESULT_STORE_ATTEMPTS:
                    raise
                LOGGER.warning(
                    "retrying result storage for %s turn %d with the same validated result",
                    job.run_id,
                    job.turn_no,
                )

    def _reconcile_inline_attempts(self) -> int:
        """Reclaim expired accepted inline work without running generation."""
        try:
            recovered = self._repository.recover_expired_inline_generation_leases(
                batch=self._config.batch_size,
            )
        except Exception:
            LOGGER.exception("inline generation lease reconciliation failed; retained for retry")
            return 0
        if recovered:
            emit_operational_event(
                LOGGER,
                "generation.lease_recovered",
                role="generation",
                executionMode="inline",
                count=recovered,
            )
        return recovered

    def _project_batch(self) -> int:
        """A bounded durable sweep, called only by the separate projection executor."""
        try:
            run_ids = self._repository.pending_assessment_projection_runs(
                batch=self._config.batch_size
            )
        except Exception:
            LOGGER.exception("assessment projection sweep failed")
            return 0
        processed = 0
        for run_id in run_ids:
            started = time.monotonic()
            projection_lag = 0
            published: tuple[object, int, object] | None = None

            def apply(persisted, results):
                nonlocal projection_lag, published
                after = project_assessment_results(persisted, results)
                projection_lag = len(after.dialogue_turns) - after.assessed_through_turn
                newest = after.assessed_through_turn
                if newest > persisted.snapshot.assessed_through_turn:
                    scored = next((item for item in results if item.turn_no == newest), None)
                    if scored is not None:
                        published = (after, newest, scored.assessment)
                return after

            try:
                outcome = self._repository.project_assessment_results(
                    run_id,
                    projector=apply,
                    retry_delay_seconds=max(1.0, self._config.poll_interval_seconds),
                    gap_backoff=self._config.projection_gap_backoff,
                )
            except Exception:
                LOGGER.exception("assessment projection failed for %s; retained for retry", run_id)
                emit_operational_event(
                    LOGGER,
                    "assessment.projection_retry",
                    role="assessment",
                    runId=run_id,
                    failureKind="projection",
                )
                continue
            if outcome is not None:
                processed += 1
                if published is not None:
                    after, turn_no, assessment = published
                    payload = assessment_ready_payload(
                        after, turn_no=turn_no, assessment=assessment
                    )
                    if payload is not None:
                        self._repository.publish_assessment_ready(
                            run_id, turn_no=turn_no, payload=payload
                        )
                        if self._config.chip_run_events_publish:
                            # Read the durable SSE chip so both feeds carry the same fact,
                            # including when SSE publication was already done for this turn.
                            self._repository.publish_assessment_run_event(run_id, turn_no=turn_no)
                self._emit_projected(outcome, projection_lag=projection_lag, started=started)
        # If another process took every listed row, or retry scheduling itself
        # failed, wait for the idle poll instead of spinning on the same candidates.
        return processed

    def _emit_projected(
        self,
        outcome: AssessmentProjectionOutcome,
        *,
        projection_lag: int,
        started: float,
    ) -> None:
        fields: dict[str, object] = {}
        if self._config.projection_gap_backoff:
            # gap이 풀리지 않는 run은 재시도마다 같은 줄을 남겼다(운영: 1초마다). 진척이 있거나
            # gap이 처음 생겼거나 60회째일 때만 남긴다.
            streak = outcome.gap_streak
            if not (
                outcome.projected_turns > 0
                or streak == 1
                or (streak > 0 and streak % PROJECTION_GAP_EVENT_EVERY == 0)
            ):
                self._emit_gap_stuck(outcome)
                return
            if streak > 0:
                fields["gapStreak"] = min(1_000_000, streak)
        emit_operational_event(
            LOGGER,
            "assessment.projected",
            role="assessment",
            runId=outcome.run_id,
            turnNo=outcome.assessed_through_turn,
            count=outcome.projected_turns,
            retryable=outcome.pending_gap,
            projectionLagTurns=min(1_000_000, max(0, projection_lag)),
            latencyMs=min(86_400_000, max(0, round((time.monotonic() - started) * 1000))),
            **fields,
        )
        self._emit_gap_stuck(outcome)

    def _emit_gap_stuck(self, outcome: AssessmentProjectionOutcome) -> None:
        if not outcome.gap_alert:
            return
        emit_operational_event(
            LOGGER,
            "assessment.projection_gap_stuck",
            role="assessment",
            runId=outcome.run_id,
            turnNo=outcome.assessed_through_turn,
            gapStreak=min(1_000_000, max(0, outcome.gap_streak)),
            gapSeconds=min(31_536_000.0, max(0.0, float(outcome.gap_seconds or 0.0))),
        )

    def _assess(
        self,
        persisted: PersistedRun,
        turn_no: int,
        *,
        job: AssessmentJob | None = None,
        deadline: float | None = None,
    ) -> StoredAssessmentResult:
        try:
            validate_run_content_bundle(
                character_uid=persisted.character_uid,
                chapter_uid=persisted.chapter_uid,
                content=persisted.content,
            )
            if (
                persisted.content.chapter.contract.chapter_key
                != persisted.snapshot.contract.chapter_key
            ):
                raise ChapterRepositoryError("run content contract differs from snapshot")
        except ChapterRepositoryError as exc:
            raise ContentReleaseInvalid("pinned run content is invalid") from exc
        prior_archives = self._prior_archives(persisted)
        prompt_input = build_assessment_prompt_input(
            persisted.snapshot,
            turn_no=turn_no,
            meeting_context=(
                MeetingContext(persisted.meeting_context)
                if persisted.meeting_context is not None
                else None
            ),
            prior_archives=prior_archives,
        )
        try:
            pipeline = self._pipeline_for(persisted)
        except (KeyError, TypeError, ValueError) as exc:
            raise ContentReleaseInvalid("pinned run content is invalid") from exc
        fingerprint = assessment_input_fingerprint(persisted, turn_no, prompt_input)
        if job is not None:
            try:
                self._repository.pin_claimed_assessment_input(
                    job.run_id,
                    turn_no,
                    claim_version=job.claim_version,
                    input_fingerprint=fingerprint,
                )
            except ConflictingAssessment as exc:
                raise ContentReleaseInvalid("assessment input fingerprint changed") from exc
        contract = persisted.content.chapter.prompt_bundle.assessment
        if contract is None or persisted.assessor_version is None:
            raise ContentReleaseInvalid("run has no assessment contract")
        persona = persisted.content.character.persona
        if deadline is not None and time.monotonic() >= deadline:
            raise AssessmentRetryBudgetExpired("assessment retry epoch expired")
        provider_started = time.monotonic()
        with self._heartbeat_state_lock:
            self._provider_in_flight += 1
        try:
            generated = pipeline.assess_turn(
                persona=persona,
                prompt_input=prompt_input,
            )
        except Exception as exc:
            self._emit_provider_failure(persisted.run_id, exc, provider_started)
            raise
        finally:
            with self._heartbeat_state_lock:
                self._provider_in_flight -= 1
        emit_operational_event(
            LOGGER,
            "provider.completed",
            role="assessment",
            runId=persisted.run_id,
            latencyMs=min(86_400_000, max(0, round((time.monotonic() - provider_started) * 1000))),
            turnNo=turn_no,
        )
        assessment = generated.assessment
        gate_table = persisted.snapshot.contract.gate_table
        affinity_gate = gate_table.affinity if gate_table is not None else None
        already_submitted = any(
            submission.turn_no == turn_no and submission.assessment == assessment
            for submission in persisted.snapshot.assessment_submissions
        )
        if (
            affinity_gate is not None
            and affinity_gate.rules_version == "affinity-rules-v2"
            and not already_submitted
        ):
            turns = persisted.snapshot.dialogue_turns
            previous = (
                turns[turn_no - 2].character_dialogue
                if turn_no > 1
                else persisted.snapshot.opening_dialogue or ""
            )
            try:
                points = score_turn(
                    character_line=previous,
                    user_line=turns[turn_no - 1].user_message,
                    prior=tuple(
                        (
                            turns[index].character_dialogue,
                            turns[index].user_message,
                        )
                        for index in range(max(0, turn_no - 3), turn_no - 1)
                    ),
                )
            except Exception as exc:
                LOGGER.warning(
                    "JEV affinity fallback for run %s turn %d: %s",
                    persisted.run_id,
                    turn_no,
                    type(exc).__name__,
                )
                points = fallback_points(
                    reason_codes=frozenset(
                        item.reason_code for item in (*assessment.reasons, *assessment.impacts)
                    ),
                    gate=affinity_gate,
                )
            assessment = replace(assessment, affinity_points=points)
        return StoredAssessmentResult(
            turn_no=turn_no,
            assessment=assessment,
            assessor_version=persisted.assessor_version,
            relationship_rule_set_version=contract.relationship_rule_set_version,
            input_fingerprint=fingerprint,
            content_ref=persisted.content.ref,
        )

    # -- 실패 처리 ---------------------------------------------------------

    def _backoff_or_fail(
        self,
        job: AssessmentJob,
        exc: BaseException,
        *,
        processing_seconds: float = 0,
    ) -> None:
        decision = AssessmentRetryPolicy(
            max_attempts=self._config.max_attempts,
            base_seconds=self._config.backoff_base_seconds,
            max_delay_seconds=self._config.backoff_max_seconds,
            budget_seconds=self._config.retry_budget_seconds,
            invalid_request_retry_seconds=self._config.invalid_request_retry_seconds,
        ).decide(
            exc,
            attempts=job.attempts + 1,
            elapsed_seconds=job.retry_elapsed_seconds + processing_seconds,
            # Explicit recovery resets `attempts` but keeps the audited failure kind; a new
            # retry epoch must not count the old 400 as a repeat.
            previous_failure_kind=job.last_failure_kind if job.attempts > 0 else None,
        )
        self._fail(
            job,
            retry_delay_seconds=decision.retry_delay_seconds,
            failure_kind=decision.failure_kind,
            failure_retryable=decision.retryable,
        )

    def _fail(
        self,
        job: AssessmentJob,
        *,
        retry_delay_seconds: float | None,
        failure_kind: str = "unknown",
        failure_retryable: bool = False,
    ) -> None:
        if self._claim_lost(job):
            return
        try:
            self._repository.fail_assessment_job(
                job.run_id,
                job.turn_no,
                retry_delay_seconds=retry_delay_seconds,
                claim_version=job.claim_version,
                failure_kind=failure_kind,
                failure_retryable=failure_retryable,
            )
        except StaleAssessmentClaim:
            LOGGER.warning(
                "assessment lease lost while failing %s turn %d (claim version %d)",
                job.run_id,
                job.turn_no,
                job.claim_version,
            )
        else:
            emit_operational_event(
                LOGGER,
                "assessment.failed" if retry_delay_seconds is None else "assessment.retry",
                role="assessment",
                runId=job.run_id,
                failureKind=failure_kind,
            )

    def _emit_provider_failure(
        self,
        run_id: str,
        exc: BaseException,
        started: float,
    ) -> None:
        emit_operational_event(
            LOGGER,
            "provider.failed",
            role="assessment",
            runId=run_id,
            failureKind=provider_failure_kind(exc),
            latencyMs=min(86_400_000, max(0, round((time.monotonic() - started) * 1000))),
        )

    # -- 재수화 -----------------------------------------------------------

    def _pipeline_for(self, persisted: PersistedRun) -> ChapterModelPipeline:
        """`(persona, profile, 자산, chapter)` revision과 배경당 파이프라인 하나 — store의
        캐시와 같은 pin 규약이다.

        계보는 키가 아니다: 아카이브 digest는 사용자마다 달라 키에 넣으면 캐시가 사용자별로
        갈린다. 살아 있는 provider 클라이언트는 저장 대상이 아니라 재구성 대상이다.
        """

        content = persisted.content
        ref = content.ref
        key = (
            ref.character_version_id,
            ref.chapter_version_id,
            ref.generation_profile_version_id,
            persisted.background,
        )
        with self._pipeline_lock:
            pipeline = self._pipelines.get(key)
            if pipeline is None:
                pipeline = self._pipeline_factory.make(
                    content=content,
                    background=persisted.background,
                )
                self._pipelines[key] = pipeline
            return pipeline

    def _prior_archives(self, persisted: PersistedRun) -> tuple[ChapterDialogueArchive, ...]:
        """이 run이 물려받은 선행 챕터 전사들(오래된 것부터).

        걷는 일 자체는 `lineage_archives_for`가 한다 — 생성 워커와 글자 그대로 같은
        사슬이라 사본을 두면 갈라진다(실제로 갈라졌다: 한쪽만 통화를 알았다).
        `RunStore._rehydrate`의 계보 복원은 프로세스-로컬 캐시와 계보 전용 레코드까지
        함께 봐야 해서 여전히 별도다.
        """

        return lineage_archives_for(self._repository, persisted)

    # -- 관측 -------------------------------------------------------------

    def _log_backlog(self) -> None:
        """평가 실행 여부와 무관하게 주기적으로 적체를 남긴다."""

        now = self._clock()
        if now - self._last_stats_log < STATS_LOG_INTERVAL_SECONDS:
            return
        self._last_stats_log = now
        pending, failed, oldest_wait = self._repository.pending_assessment_stats()
        self._emit_worker_heartbeat()
        # FAILED도 남긴다 — 그 잡은 자기 run의 커서를 영원히 세워 두므로 적체 0인 조용한
        # 워커와 좌초한 run이 로그에서 구분되지 않으면 아무도 알아채지 못한다.
        if pending or failed:
            LOGGER.info(
                "assessment backlog: %d pending, %d failed, oldest waiting %.1fs",
                pending,
                failed,
                oldest_wait or 0.0,
            )
            emit_operational_event(
                LOGGER,
                "worker.backlog",
                role="assessment",
                pending=pending,
                failed=failed,
                oldestPendingSeconds=oldest_wait or 0.0,
            )

    def _emit_worker_heartbeat(self, *, force: bool = False) -> None:
        now = self._clock()
        with self._heartbeat_state_lock:
            if not force and now - self._last_heartbeat < STATS_LOG_INTERVAL_SECONDS:
                return
            self._last_heartbeat = now
            in_flight = self._in_flight
            provider_in_flight = self._provider_in_flight
        emit_operational_event(
            LOGGER,
            "worker.heartbeat",
            role="assessment",
            inFlight=in_flight,
            providerInFlight=provider_in_flight,
        )


__all__ = ["AssessmentWorker", "WorkerConfig"]
