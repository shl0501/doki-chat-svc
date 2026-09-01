"""assessment outbox를 비우는 폴링 루프 (스펙 §6).

한 바퀴(`run_once`)는 세 걸음이다.

```text
recover_expired_leases()            # 죽은 워커의 잡 회수(스윕은 별도 프로세스가 아니다)
claim_assessment_jobs(batch, lease) # RESOLVING 우선 + created FIFO, SKIP LOCKED
run별 그룹마다(그룹끼리 병렬, 그룹 안은 turn 순):
  load_run → assessor 호출 → submit_assessment → record_claimed_assessment
```

**assessor 호출은 트랜잭션 밖이다.** 저장소 호출은 claim / atomic record+complete의 짧은
트랜잭션으로 나뉘고, 그 사이의 긴 provider 호출은 lease가 지킨다. 워커를 몇 개 띄워도 같은
잡을 두 번 배달하지 않으며(`SKIP LOCKED`), 중복 실행이 나더라도 claim fence와
`(run_id, turn_no, assessor_version)` 멱등 키, ordered projector가 흡수한다.

**커서는 만지지 않는다.** `assessed_through_turn`을 전진시키는 것은 저장소의 claimed record
하나뿐이고, 워커는 런타임의 `submit_assessment`가 만든 after 스냅샷을 그대로 넘길 뿐이다.
out-of-order 도착(6턴이 5턴보다 먼저)은 런타임이 이미 처리한다 — 제출만 저장되고 projector는
`assessed_through_turn + 1`이 생겼을 때만 순서대로 전진한다.

실패 분류(스펙 §6 "조용한 오판정 없음"):

* `SplitOutputInvalidAfterRepair` / `AuthorClientError` / 예기치 못한 예외 —
  `attempts+1 < max_attempts`면 지수 backoff 재시도, 소진하면 FAILED.
* `ConflictingAssessment` — 즉시 FAILED. 같은 멱등 키에 다른 payload가 이미 있으므로
  다시 불러도 통과할 수 없다.
* `ConcurrentRunUpdate` — 같은 assessment로 새 스냅샷 위에서 재시도한다(attempts 불변,
  provider 재호출 없음). 이미 저장돼 있으면 그때만 완료로 본다.
* `UnknownRun` / `ChapterRuntimeViolation` — 즉시 FAILED. 상태에서 오는 거부라 재시도가
  바꿀 수 없다(잡은 FK로 run에 묶여 있으므로 방어적 분기다).

FAILED가 된 잡은 그 run의 커서를 영원히 그 턴 앞에 세워 둔다. 정산은 barrier에서 멈추고,
사람이 볼 수 있게 남는다 — 추정 state로 통과시키는 것보다 낫다는 것이 스펙의 선택이다.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from relationship_quest_chat.application.assessment_input import (
    build_assessment_prompt_input,
    pass_archive_of,
)
from relationship_quest_chat.application.chapter_generation import (
    ChapterModelPipeline,
    SplitOutputInvalidAfterRepair,
)
from relationship_quest_chat.application.chapter_runtime import (
    ChapterRuntime,
    ChapterRuntimeViolation,
)
from relationship_quest_chat.application.errors import RuntimeUseCaseError
from relationship_quest_chat.application.pipeline import PipelineFactory
from relationship_quest_chat.domain.assessment.models import TurnAssessment
from relationship_quest_chat.domain.chapter.models import MeetingContext
from relationship_quest_chat.domain.chapter.transcript import ChapterDialogueArchive
from relationship_quest_chat.domain.content.resolvers import (
    resolve_quest,
    resolve_quest_chapter,
)
from relationship_quest_chat.domain.relationship.rules import RelationshipRuleSet
from relationship_quest_chat.operations.events import (
    emit_operational_event,
    provider_failure_kind,
)
from relationship_quest_chat.ports.author import AuthorClientError
from relationship_quest_chat.ports.chapter_run_repository import (
    AssessmentJob,
    ChapterRunRepository,
    ConcurrentRunUpdate,
    ConflictingAssessment,
    PersistedRun,
    StaleAssessmentClaim,
    UnknownRun,
)
from relationship_quest_chat.ports.content_registry import ContentDefinitionSource

if TYPE_CHECKING:
    from relationship_quest_chat.config import RuntimeSettings

LOGGER = logging.getLogger("relationship_quest_chat.assessment_worker")

# claimed record의 CAS가 밀렸을 때 **같은 assessment로** 다시 시도하는 횟수.
# provider를 다시 부르지 않으므로 싸고, 커서를 옮긴 다른 워커의 결과를 읽고 그 위에
# 얹는 것이 유일하게 옳은 동작이다. 이 횟수를 넘기는 경합은 병리적 상황이므로 backoff로
# 넘긴다(그때는 attempts가 는다).
MAX_CURSOR_RETRIES = 3

# `run_forever`가 유휴일 때 대기 적체를 남기는 주기(§6.1의 "PENDING 잡 최고 대기 시간").
STATS_LOG_INTERVAL_SECONDS = 60.0


@dataclass(frozen=True, slots=True)
class WorkerConfig:
    """한 워커 프로세스의 손잡이 전부.

    `batch_size`는 한 번에 claim할 잡 수이고, `max_in_flight`는 서로 다른 run에서 동시에
    실행할 assessor 호출 상한이다. 같은 run의 잡은 turn 번호 순서대로 하나씩 실행한다.
    """

    poll_interval_seconds: float = 0.5
    batch_size: int = 4
    max_in_flight: int = 4
    lease_seconds: float = 120.0
    max_attempts: int = 3
    backoff_base_seconds: float = 2.0  # retry n → base * 2**(n-1)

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
        content_source: ContentDefinitionSource,
        # B008 is a false positive for a frozen dataclass: the default is an immutable
        # value, not per-call mutable state, and every worker shares it harmlessly.
        config: WorkerConfig = WorkerConfig(),  # noqa: B008
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._repository = repository
        self._pipeline_factory = pipeline_factory
        self._content_source = content_source
        self._config = config
        self._clock = clock
        self._runtime = ChapterRuntime()
        self._pipelines: dict[tuple[object, ...], ChapterModelPipeline] = {}
        self._last_stats_log = 0.0
        self._last_heartbeat = 0.0
        self._heartbeat_state_lock = threading.Lock()
        self._in_flight = 0

    # -- 루프 --------------------------------------------------------------

    def run_once(self) -> int:
        """스윕 → claim → 처리. 반환값은 이번 바퀴에 **집은** 잡 수다.

        실패로 끝난 잡도 센다: 이 수는 "얼마나 일했나"이지 "얼마나 성공했나"가 아니며,
        `run_forever`는 이 값이 0일 때만 잠든다.
        """

        return asyncio.run(self._run_once())

    async def _run_once(self) -> int:
        recovered = await asyncio.to_thread(self._repository.recover_expired_leases)
        if recovered:
            LOGGER.warning("recovered %d expired assessment lease(s)", recovered)
            emit_operational_event(
                LOGGER,
                "assessment.lease_recovered",
                role="assessment",
                count=recovered,
            )
        jobs = await asyncio.to_thread(
            self._repository.claim_assessment_jobs,
            batch=self._config.batch_size,
            lease_seconds=self._config.lease_seconds,
        )
        if jobs:
            emit_operational_event(
                LOGGER,
                "assessment.claimed",
                role="assessment",
                count=len(jobs),
                inFlight=len(jobs),
            )
        heartbeat_stop = threading.Event()
        heartbeat: threading.Thread | None = None
        if jobs:
            with self._heartbeat_state_lock:
                self._in_flight = len(jobs)
            heartbeat = threading.Thread(
                target=self._heartbeat_during_work,
                args=(heartbeat_stop,),
                name="assessment-heartbeat",
            )
            heartbeat.start()
        try:
            jobs_by_run: dict[str, list[AssessmentJob]] = {}
            for job in jobs:
                jobs_by_run.setdefault(job.run_id, []).append(job)
            semaphore = asyncio.Semaphore(self._config.max_in_flight)
            results = await asyncio.gather(
                *(
                    self._process_run_group(
                        tuple(sorted(run_jobs, key=lambda item: item.turn_no)),
                        semaphore,
                    )
                    for run_jobs in jobs_by_run.values()
                ),
                return_exceptions=True,
            )
            for result in results:
                if isinstance(result, BaseException):
                    raise result
        finally:
            if heartbeat is not None:
                heartbeat_stop.set()
                heartbeat.join()
        return len(jobs)

    async def _process_run_group(
        self,
        jobs: tuple[AssessmentJob, ...],
        semaphore: asyncio.Semaphore,
    ) -> None:
        async with semaphore:
            await asyncio.to_thread(self._process_run_jobs, jobs)

    def _process_run_jobs(self, jobs: tuple[AssessmentJob, ...]) -> None:
        first_error: BaseException | None = None
        for job in jobs:
            try:
                self._process(job)
            except BaseException as exc:  # noqa: BLE001 - claim한 같은 run의 뒤 turn도 비운다
                if first_error is None:
                    first_error = exc
            finally:
                with self._heartbeat_state_lock:
                    self._in_flight -= 1
        if first_error is not None:
            raise first_error

    def _heartbeat_during_work(self, stop: threading.Event) -> None:
        while not stop.wait(STATS_LOG_INTERVAL_SECONDS):
            self._emit_worker_heartbeat(force=True)

    def run_forever(self, *, stop: threading.Event) -> None:
        """`stop`이 설정될 때까지 폴링한다.

        graceful 종료의 정의가 여기 있다 — 신호는 새 claim을 멈출 뿐이고, 이미 집은
        배치는 `run_once`가 끝까지 처리한 뒤에 루프를 빠져나간다. 한 바퀴가 통째로
        실패해도(예: DB 재기동) 프로세스를 죽이지 않고 다음 주기에 다시 시도한다 —
        잡은 DB에 있으므로 사라지지 않는다.
        """

        LOGGER.info(
            "assessment-worker started "
            "(batch=%d, max_in_flight=%d, poll=%.2fs, lease=%.0fs, max_attempts=%d)",
            self._config.batch_size,
            self._config.max_in_flight,
            self._config.poll_interval_seconds,
            self._config.lease_seconds,
            self._config.max_attempts,
        )
        emit_operational_event(LOGGER, "worker.started", role="assessment", inFlight=0)
        self._emit_worker_heartbeat(force=True)
        try:
            while not stop.is_set():
                self._emit_worker_heartbeat()
                try:
                    processed = self.run_once()
                except Exception:  # noqa: BLE001 - 감독 루프는 어떤 이유로도 죽지 않는다
                    LOGGER.exception("assessment sweep failed; retrying after the poll interval")
                    stop.wait(self._config.poll_interval_seconds)
                    continue
                if processed:
                    continue
                self._log_backlog()
                stop.wait(self._config.poll_interval_seconds)
        finally:
            LOGGER.info("assessment-worker stopped")
            emit_operational_event(LOGGER, "worker.stopped", role="assessment", inFlight=0)

    # -- 잡 처리 -----------------------------------------------------------

    def _process(self, job: AssessmentJob) -> None:
        started = self._clock()
        try:
            persisted = self._repository.load_run(job.run_id)
        except UnknownRun:
            # 잡은 FK로 run에 묶여 있으므로 정상 경로에서는 불가능하다. 재시도해도 같은
            # 결과이므로 조용히 반복하지 않고 FAILED로 남긴다.
            LOGGER.error("assessment job references an unknown run: %s", job.run_id)
            self._fail(job, retry_delay_seconds=None)
            return

        try:
            assessment, rules = self._assess(persisted, job.turn_no)
        except (SplitOutputInvalidAfterRepair, AuthorClientError) as exc:
            # 기대되는 두 실패다 — repair 후에도 무효인 출력, 그리고 전송 실패(429·timeout
            # 등). 둘 다 다시 부르면 통과할 수 있으므로 backoff 재시도 대상이다.
            self._backoff_or_fail(job, exc)
            return
        except Exception as exc:  # noqa: BLE001 - 잡 하나의 사고가 루프를 멈추지 않는다
            # 예기치 못한 실패는 같은 정책으로 다루되 traceback을 남긴다 — 알려진 클래스가
            # 아니라는 사실 자체가 조사 대상이다.
            LOGGER.exception("unexpected failure assessing %s turn %d", job.run_id, job.turn_no)
            self._backoff_or_fail(job, exc)
            return

        try:
            self._record(persisted, job, assessment, rules)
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
            self._fail(job, retry_delay_seconds=None)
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
        except Exception as exc:  # noqa: BLE001
            # 저장 단계의 예기치 못한 실패(예: DB 단절)는 재시도 가치가 있다. assessment는
            # 다시 생성되지만, 그래도 유실보다 낫다.
            LOGGER.exception("unexpected failure recording %s turn %d", job.run_id, job.turn_no)
            self._backoff_or_fail(job, exc)
            return

        LOGGER.info(
            "assessed %s turn %d in %.2fs (attempt %d)",
            job.run_id,
            job.turn_no,
            self._clock() - started,
            job.attempts + 1,
        )
        emit_operational_event(
            LOGGER,
            "assessment.completed",
            role="assessment",
            runId=job.run_id,
            latencyMs=max(0, round((self._clock() - started) * 1000)),
        )

    def _record(
        self,
        persisted: PersistedRun,
        job: AssessmentJob,
        assessment: TurnAssessment,
        rules: RelationshipRuleSet,
    ) -> None:
        """제출 → projection → 영속. CAS가 밀리면 새 스냅샷 위에서 다시 얹는다.

        `ConcurrentRunUpdate`는 "누가 커서를 옮겼다"는 뜻이지 "내 턴이 반영됐다"는 뜻이
        아니다(내 턴이 이미 저장돼 있었다면 claimed record가 payload 동등 no-op으로
        완료한다). 그래서 새로 읽어서 다시 얹고, 이미 저장돼 있어도 현재 claim을 검증한
        같은 atomic API로 잡을 완료한다.
        """

        current = persisted
        for _ in range(MAX_CURSOR_RETRIES):
            snapshot = current.snapshot
            if any(
                submission.turn_no == job.turn_no for submission in snapshot.assessment_submissions
            ):
                # 다른 워커가 이미 이 턴을 저장했다(중복 배달). 현재 claim을 검증한 뒤
                # payload 동등 no-op과 DONE 전이를 한 원자 단위로 수행한다.
                LOGGER.info(
                    "assessment for %s turn %d already stored; completing job",
                    job.run_id,
                    job.turn_no,
                )
                self._repository.record_claimed_assessment(
                    job.run_id,
                    turn_no=job.turn_no,
                    before=snapshot,
                    after=snapshot,
                    claim_version=job.claim_version,
                )
                return
            after = self._runtime.submit_assessment(
                snapshot,
                turn_no=job.turn_no,
                assessment=assessment,
                relationship_rules=rules,
            )
            try:
                self._repository.record_claimed_assessment(
                    job.run_id,
                    turn_no=job.turn_no,
                    before=snapshot,
                    after=after,
                    claim_version=job.claim_version,
                )
                return
            except ConcurrentRunUpdate:
                LOGGER.info(
                    "assessment cursor moved under %s turn %d; retrying on a fresh snapshot",
                    job.run_id,
                    job.turn_no,
                )
                current = self._repository.load_run(job.run_id)
        raise ConcurrentRunUpdate(
            f"assessment cursor kept moving under {job.run_id} turn {job.turn_no}"
        )

    def _assess(
        self, persisted: PersistedRun, turn_no: int
    ) -> tuple[TurnAssessment, RelationshipRuleSet]:
        # 계보는 한 번만 걷는다 — prompt input과 파이프라인 키가 같은 아카이브를 쓴다.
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
        pipeline = self._pipeline_for(persisted, prior_archives)
        persona = self._pipeline_factory.persona_for(self._persona_revision(persisted))
        provider_started = self._clock()
        try:
            generated = pipeline.assess_turn(
                persona=persona,
                prompt_input=prompt_input,
            )
        except Exception as exc:
            self._emit_provider_failure(persisted.run_id, exc, provider_started)
            raise
        emit_operational_event(
            LOGGER,
            "provider.completed",
            role="assessment",
            runId=persisted.run_id,
            latencyMs=max(0, round((self._clock() - provider_started) * 1000)),
        )
        # 이 run이 pin한 번들의 규칙표. validator가 방금 이 규칙표로 통과시킨 assessment를
        # 같은 규칙표로 project해야 장부 버전이 섞이지 않는다.
        return generated.assessment, pipeline.relationship_rules

    # -- 실패 처리 ---------------------------------------------------------

    def _backoff_or_fail(self, job: AssessmentJob, exc: BaseException) -> None:
        attempts = job.attempts + 1
        if attempts >= self._config.max_attempts:
            LOGGER.error(
                "assessment for %s turn %d failed on attempt %d/%d — marking FAILED "
                "(the run will halt at its settlement barrier): %s",
                job.run_id,
                job.turn_no,
                attempts,
                self._config.max_attempts,
                exc,
            )
            self._fail(
                job,
                retry_delay_seconds=None,
                failure_kind=provider_failure_kind(exc),
            )
            return
        delay = self._config.backoff_base_seconds * (2 ** (attempts - 1))
        LOGGER.warning(
            "assessment for %s turn %d failed on attempt %d/%d; retrying in %.1fs: %s",
            job.run_id,
            job.turn_no,
            attempts,
            self._config.max_attempts,
            delay,
            exc,
        )
        self._fail(
            job,
            retry_delay_seconds=delay,
            failure_kind=provider_failure_kind(exc),
        )

    def _fail(
        self,
        job: AssessmentJob,
        *,
        retry_delay_seconds: float | None,
        failure_kind: str = "unknown",
    ) -> None:
        try:
            self._repository.fail_assessment_job(
                job.run_id,
                job.turn_no,
                retry_delay_seconds=retry_delay_seconds,
                claim_version=job.claim_version,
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
            latencyMs=max(0, round((self._clock() - started) * 1000)),
        )

    # -- 재수화 -----------------------------------------------------------

    def _pipeline_for(
        self, persisted: PersistedRun, archives: tuple[ChapterDialogueArchive, ...]
    ) -> ChapterModelPipeline:
        """`(persona, profile, 자산, chapter, 계보)`revision당 파이프라인 하나 — store의
        캐시와 같은 pin 규약이다.

        살아 있는 provider 클라이언트는 저장 대상이 아니라 재구성 대상이다.
        """

        pins = self._pins(persisted)
        quest = resolve_quest(self._content_source, pins["quest"])
        chapter_content = resolve_quest_chapter(self._content_source, quest, persisted.chapter_uid)
        key = (
            self._persona_revision(persisted),
            pins["relationship_profile"],
            pins["chapter_asset"],
            persisted.chapter_uid,
            pins.get("chapter_definition", "legacy"),
            pins.get("split_prompt_bundle", "legacy"),
            tuple(f"{a.run_id}:{a.chapter_uid}:{len(a.messages)}" for a in archives),
        )
        pipeline = self._pipelines.get(key)
        if pipeline is None:
            pipeline = self._pipeline_factory.make(
                persona_revision=self._persona_revision(persisted),
                profile_revision=pins["relationship_profile"],
                character_uid=persisted.character_uid,
                chapter_uid=persisted.chapter_uid,
                chapter_key=chapter_content.definition.chapter_key,
                assets=chapter_content.assets,
                prior_archives=archives,
                contract=chapter_content.contract,
                chapter_definition=chapter_content.definition,
                prompt_bundle=chapter_content.prompt_bundle,
                prompt_frame=chapter_content.prompt_frame,
                required_predecessors=quest.predecessors(persisted.chapter_uid),
            )
            self._pipelines[key] = pipeline
        return pipeline

    def _pins(self, persisted: PersistedRun) -> dict[str, str]:
        """run이 pin한 콘텐츠 revision. pin 없는 행은 현행 pointer로 채우지 않는다."""

        if not persisted.content_revisions:
            raise RuntimeUseCaseError("run is missing required content pins")
        pins = dict(persisted.content_revisions)
        if not pins.get("quest") or not pins.get("chapter_definition"):
            raise RuntimeUseCaseError("run is missing required content pins")
        return pins

    def _persona_revision(self, persisted: PersistedRun) -> str:
        pins = self._pins(persisted)
        quest_revision = pins["quest"]
        return (
            pins.get("persona")
            or resolve_quest(self._content_source, quest_revision).persona_revision
        )

    def _prior_archives(self, persisted: PersistedRun) -> tuple[ChapterDialogueArchive, ...]:
        """이 run이 물려받은 선행 챕터 PASS 전사들(오래된 것부터).

        `RunStore._rehydrate`의 계보 복원과 같은 일을 하지만, 프로세스-로컬 캐시가
        없는 워커 버전이다 — store 쪽은 캐시와 계보 전용 레코드까지 함께 봐야 해서 그대로
        재사용할 수 없다. 공유하는 것은 실제 계산인 `pass_archive_of`(전사에서 아카이브를
        투영하는 함수)다.
        """

        chain: list[ChapterDialogueArchive] = []
        seen: set[str] = set()
        ancestor_id = persisted.carryover_from_run_id
        owner = persisted.user_id
        while ancestor_id is not None:
            if ancestor_id in seen:
                raise ValueError(f"carryover lineage has a cycle at {ancestor_id}")
            seen.add(ancestor_id)
            ancestor = self._repository.load_run(ancestor_id, user_id=owner)
            archive = pass_archive_of(
                ancestor.snapshot,
                ancestor.quest_session_id,
                chapter_uid=ancestor.chapter_uid,
            )
            if archive is None:
                raise ValueError(f"carryover ancestor is not a PASS run: {ancestor_id}")
            chain.append(archive)
            ancestor_id = ancestor.carryover_from_run_id
        return tuple(reversed(chain))

    # -- 관측 -------------------------------------------------------------

    def _log_backlog(self) -> None:
        """유휴일 때 적체를 남긴다 — 워커에는 HTTP 헬스가 없다(§6.1)."""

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
        emit_operational_event(
            LOGGER,
            "worker.heartbeat",
            role="assessment",
            inFlight=in_flight,
        )


__all__ = ["AssessmentWorker", "WorkerConfig"]
