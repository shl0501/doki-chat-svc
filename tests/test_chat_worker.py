"""태스크 7 — assessment outbox 워커와 final barrier.

전부 in-memory adapter + 스크립트된 pipeline 더블이다(실 provider 호출 금지 규율).
마지막 `@pg` 스모크 하나만 PostgreSQL adapter로 같은 흐름을 실제 `SKIP LOCKED` 경로에서 돈다.

`ScriptedPipeline`은 **호출 순서**로 스크립트를 소비하므로 out-of-order 처리를 검증할 수
없다 — 그래서 이 파일은 사용자 발화를 키로 대사·assessment를 돌려주는 `TurnKeyedPipeline`을
쓴다. 워커가 턴 2를 먼저 집어도 그 턴의 assessment가 나온다.

시계는 두 개다. 저장소(잡 backoff·lease)는 주입된 `FakeClock`을 쓰고, store의 barrier는
실제 벽시계를 쓴다(폴링 간격 0.25초). 그래서 backoff/lease 테스트는 시간을 전진시켜 즉시
끝나고, barrier 테스트만 실제로 0.3~0.5초를 기다린다.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from pathlib import Path
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.adapters.http import app as app_module
from relationship_quest_chat.adapters.http.service import (
    ASSESSMENT_MODE_ENQUEUE,
    DEFAULT_LOCAL_USER_ID,
    RunStore,
)
from relationship_quest_chat.adapters.storage.in_memory import (
    InMemoryChapterRunRepository,
)
from relationship_quest_chat.application.chapter_runtime import ChapterRuntime
from relationship_quest_chat.application.errors import AssessmentBarrierTimeout
from relationship_quest_chat.assessment_worker import loop as assessment_loop
from relationship_quest_chat.assessment_worker.loop import AssessmentWorker, WorkerConfig
from relationship_quest_chat.domain.chapter.models import ChapterStatus
from relationship_quest_chat.domain.relationship.models import RelationshipAxis
from relationship_quest_chat.domain.relationship.rules import RelationshipRuleSet
from relationship_quest_chat.ports.author import AuthorClientError
from relationship_quest_chat.ports.chapter_run_repository import (
    AssessmentJob,
    ConflictingAssessment,
    PersistedRun,
    StaleAssessmentClaim,
)
from tests.content_contracts import (
    ACTIVE_CH1_UID,
    ACTIVE_CH2_UID,
    ACTIVE_CHARACTER_UID,
    chapter_content,
    quest_spec,
)
from tests.test_poc_live_generation import (
    ScriptedPipelineFactory,
    StubAssessment,
    StubDialogue,
    assessment_stage_failure,
    musical_preference_disclosed,
    simple_assessment,
)

REPO = Path(__file__).resolve().parents[1]
_DATA_CONTENT_SOURCE = FileContentSource(REPO / "data")

_MUSICAL_LINE = "저는 뮤지컬을 자주 보러 가요. 같은 장면도 배우마다 달라서 재미있더라고요."
_FINAL_LINE = "좋아요. 작품이랑 일정은 맞춰 봐요."
_PROPOSAL = "다음에 같이 뮤지컬 보러 가실래요?"

# 4턴이면 ch1 PASS 조건(positive meaningful >= 4, distinct reasons >= 2, 3턴째 대사의
# CHARACTER_PREFERENCE_DISCLOSED:MUSICAL)을 정확히 채운다 —
# `tests/test_poc_store_persistence.py`의 PASS 스크립트와 같은 구성이다.
_TURNS: tuple[tuple[str, str], ...] = (
    ("안녕하세요, 만나서 반가워요.", "아, 그런 생각 자주 해요. 오늘은 날도 괜찮네요."),
    ("저는 조용한 카페에서 책 읽는 걸 즐겨요.", "음… 듣고 보니 그렇네요. 조금 더 이야기해 볼래요?"),
    ("요즘 공연은 자주 보시는 편인가요?", _MUSICAL_LINE),
    ("저는 주말마다 이 근처를 산책해요.", "그 말, 의외로 마음에 남네요. 계속해 주실래요?"),
)


def _operational_payloads(caplog: pytest.LogCaptureFixture) -> list[dict[str, object]]:
    payloads: list[dict[str, object]] = []
    for record in caplog.records:
        try:
            payload = json.loads(record.message)
        except (json.JSONDecodeError, TypeError):
            continue
        if payload.get("schemaVersion") == "rqc-ops-event-v1":
            payloads.append(payload)
    return payloads


class FakeClock:
    """저장소에 주입하는 벽시계 대역 — 잡 backoff와 lease 만료를 결정론적으로 만든다."""

    def __init__(self, now: float = 1_700_000_000.0) -> None:
        self._now = now

    def __call__(self) -> float:
        return self._now

    def advance(self, seconds: float) -> None:
        self._now += seconds


class TurnKeyedPipeline:
    """`ChapterModelPipeline` 모양 더블 — 스크립트를 **순서**가 아니라 사용자 발화로 찾는다."""

    def __init__(
        self,
        *,
        dialogue: dict[str, str] | None = None,
        assessments: dict[str, object] | None = None,
        final_dialogue: str = _FINAL_LINE,
        assess_error: BaseException | None = None,
        relationship_rules: RelationshipRuleSet | None = None,
    ) -> None:
        # 실 파이프라인처럼 "이 run의 규칙표"를 노출한다. 기본은 v1 — 기존 스크립트가
        # 쓰는 8코드 그대로.
        self.relationship_rules = relationship_rules or RelationshipRuleSet.bootstrap()
        self._dialogue = dialogue or {user: line for user, line in _TURNS}
        self._assessments = assessments or _default_assessments()
        self._final_dialogue = final_dialogue
        self._assess_error = assess_error
        self.assess_calls: list[object] = []
        self.dialogue_calls: list[object] = []
        self.dialogue_kwargs: list[dict[str, object]] = []
        self.final_calls: list[object] = []

    def generate_dialogue(self, *, persona, prompt_input, **kwargs):
        self.dialogue_calls.append(prompt_input)
        self.dialogue_kwargs.append(kwargs)
        return StubDialogue(self._dialogue[prompt_input.current_user_message])

    def assess_turn(self, *, persona, prompt_input, **kwargs):
        self.assess_calls.append(prompt_input)
        if self._assess_error is not None:
            raise self._assess_error
        return StubAssessment(self._assessments[prompt_input.current_user_message])

    def generate_final_dialogue(self, *, persona, prompt_input, **kwargs):
        self.final_calls.append(prompt_input)
        return StubDialogue(self._final_dialogue)


def _default_assessments() -> dict[str, object]:
    users = [user for user, _ in _TURNS]
    return {
        users[0]: simple_assessment("RESPECTFUL_CURIOSITY", RelationshipAxis.FAMILIARITY),
        users[1]: simple_assessment("THOUGHTFUL_SELF_DISCLOSURE", RelationshipAxis.TRUST),
        users[2]: simple_assessment(
            "RESPECTFUL_CURIOSITY",
            RelationshipAxis.FAMILIARITY,
            topics=(musical_preference_disclosed("뮤지컬을 자주 보러 가요"),),
        ),
        users[3]: simple_assessment("THOUGHTFUL_SELF_DISCLOSURE", RelationshipAxis.TRUST),
    }


def _store(
    repository,
    pipeline: TurnKeyedPipeline,
    *,
    final_barrier_timeout_seconds: float = 5.0,
) -> RunStore:
    return RunStore(
        pipeline_factory=ScriptedPipelineFactory(pipeline),
        content_source=getattr(repository, "content_source", None),
        repository=repository,
        assessment_mode=ASSESSMENT_MODE_ENQUEUE,
        final_barrier_timeout_seconds=final_barrier_timeout_seconds,
    )


def _worker(
    repository,
    pipeline: TurnKeyedPipeline,
    *,
    config: WorkerConfig | None = None,
    clock=time.time,
) -> AssessmentWorker:
    return AssessmentWorker(
        repository=repository,
        pipeline_factory=ScriptedPipelineFactory(pipeline),
        content_source=getattr(repository, "content_source", _DATA_CONTENT_SOURCE),
        config=config or WorkerConfig(),
        clock=clock,
    )


def _open_run(store: RunStore) -> str:
    created = store.create(character_uid=ACTIVE_CHARACTER_UID, chapter_uid=ACTIVE_CH1_UID)
    return created["runId"]


def _send_turns(store: RunStore, run_id: str, count: int) -> dict:
    dto: dict = {}
    for user_message, _ in _TURNS[:count]:
        dto = store.send_message(run_id, user_message)
    return dto


def test_enqueue_mode_returns_before_assessment() -> None:
    """대사는 즉시 돌려주고 assessment는 잡으로만 남는다 — 커서도 반응도 없다."""

    repository = InMemoryChapterRunRepository(clock=FakeClock())
    pipeline = TurnKeyedPipeline()
    store = _store(repository, pipeline)
    run_id = _open_run(store)

    dto = store.send_message(run_id, _TURNS[0][0])

    assert dto["characterDialogue"] == _TURNS[0][1]
    # assessment가 안 돌았으므로 이번 턴의 반응은 존재하지 않는다(추정 금지).
    assert "reaction" not in dto
    assert dto["debug"]["assessedThroughTurn"] == 0
    assert dto["debug"]["pendingAssessmentTurns"] == [1]
    assert dto["relationship"]["axes"] == store.get(run_id)["relationship"]["axes"]
    # 인라인 모드였다면 여기서 assessor가 불렸다.
    assert pipeline.assess_calls == []
    assert repository.pending_assessment_stats()[0] == 1


def test_run_once_processes_job_and_projects(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    repository = InMemoryChapterRunRepository(clock=FakeClock())
    pipeline = TurnKeyedPipeline()
    store = _store(repository, pipeline)
    run_id = _open_run(store)
    before = store.send_message(run_id, _TURNS[0][0])["relationship"]["axes"]

    processed = _worker(repository, pipeline).run_once()

    assert processed == 1
    dto = store.get(run_id)
    assert dto["debug"]["assessedThroughTurn"] == 1
    assert dto["debug"]["pendingAssessmentTurns"] == []
    assert dto["relationship"]["axes"]["familiarity"] > before["familiarity"]
    assert repository.pending_assessment_stats() == (0, 0, None)
    # 워커는 assessor만 부른다 — 대사는 이미 커밋됐다.
    assert len(pipeline.assess_calls) == 1
    assert pipeline.assess_calls[0].character_dialogue == _TURNS[0][1]
    assert pipeline.assess_calls[0].current_user_message == _TURNS[0][0]
    # 빌더는 대상 턴 **앞**의 전사만 history로 싣는다(첫 턴이므로 비어 있다).
    assert pipeline.assess_calls[0].history == ()
    operational = _operational_payloads(caplog)
    assert [
        payload["event"]
        for payload in operational
        if payload["event"] in {"assessment.claimed", "provider.completed", "assessment.completed"}
    ] == ["assessment.claimed", "provider.completed", "assessment.completed"]
    completed = [payload for payload in operational if payload["event"] == "assessment.completed"][
        -1
    ]
    assert completed["role"] == "assessment"
    assert completed["runId"] == run_id
    assert isinstance(completed["latencyMs"], int)
    assert _TURNS[0][0] not in json.dumps(operational, ensure_ascii=False)
    assert _TURNS[0][1] not in json.dumps(operational, ensure_ascii=False)


class _ClaimedBatchRepository:
    def __init__(self, jobs: tuple[AssessmentJob, ...]) -> None:
        self._jobs = jobs
        self.claim_calls: list[tuple[int, float]] = []

    def recover_expired_leases(self) -> int:
        return 0

    def claim_assessment_jobs(
        self, *, batch: int, lease_seconds: float
    ) -> tuple[AssessmentJob, ...]:
        self.claim_calls.append((batch, lease_seconds))
        jobs, self._jobs = self._jobs, ()
        return jobs


def _orchestration_worker(
    jobs: tuple[AssessmentJob, ...],
    *,
    config: WorkerConfig,
) -> tuple[AssessmentWorker, _ClaimedBatchRepository]:
    repository = _ClaimedBatchRepository(jobs)
    worker = AssessmentWorker(
        repository=repository,
        pipeline_factory=object(),
        content_source=object(),
        config=config,
    )
    return worker, repository


def test_run_once_parallelizes_different_runs_up_to_max_in_flight(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    jobs = tuple(
        AssessmentJob(run_id=f"run_{index}", turn_no=1, attempts=0, claim_version=1)
        for index in range(3)
    )
    worker, repository = _orchestration_worker(
        jobs,
        config=WorkerConfig(batch_size=3, max_in_flight=2),
    )
    lock = threading.Lock()
    two_started = threading.Event()
    active = 0
    maximum_active = 0

    def process(_job: AssessmentJob) -> None:
        nonlocal active, maximum_active
        with lock:
            active += 1
            maximum_active = max(maximum_active, active)
            if active == 2:
                two_started.set()
        assert two_started.wait(timeout=1.0)
        with lock:
            active -= 1

    monkeypatch.setattr(worker, "_process", process)

    assert worker.run_once() == 3
    assert maximum_active == 2
    assert repository.claim_calls == [(3, 120.0)]


def test_run_once_processes_each_run_in_turn_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    jobs = (
        AssessmentJob(run_id="run_a", turn_no=2, attempts=0, claim_version=1),
        AssessmentJob(run_id="run_b", turn_no=1, attempts=0, claim_version=1),
        AssessmentJob(run_id="run_a", turn_no=1, attempts=0, claim_version=1),
    )
    worker, _repository = _orchestration_worker(
        jobs,
        config=WorkerConfig(batch_size=3, max_in_flight=2),
    )
    processed_by_run: dict[str, list[int]] = {}
    lock = threading.Lock()

    def process(job: AssessmentJob) -> None:
        with lock:
            processed_by_run.setdefault(job.run_id, []).append(job.turn_no)

    monkeypatch.setattr(worker, "_process", process)

    assert worker.run_once() == 3
    assert processed_by_run == {"run_a": [1, 2], "run_b": [1]}


def test_run_forever_finishes_all_claimed_run_groups_after_stop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    jobs = tuple(
        AssessmentJob(run_id=f"run_{index}", turn_no=1, attempts=0, claim_version=1)
        for index in range(2)
    )
    worker, repository = _orchestration_worker(
        jobs,
        config=WorkerConfig(batch_size=2, max_in_flight=2),
    )
    stop = threading.Event()
    release = threading.Event()
    both_started = threading.Event()
    lock = threading.Lock()
    started: list[str] = []
    finished: list[str] = []

    def process(job: AssessmentJob) -> None:
        with lock:
            started.append(job.run_id)
            if len(started) == 2:
                both_started.set()
        assert release.wait(timeout=2.0)
        with lock:
            finished.append(job.run_id)

    monkeypatch.setattr(worker, "_process", process)
    thread = threading.Thread(target=worker.run_forever, kwargs={"stop": stop})
    thread.start()
    try:
        assert both_started.wait(timeout=1.0)
        stop.set()
    finally:
        release.set()
        thread.join(timeout=2.0)

    assert not thread.is_alive()
    assert set(finished) == {"run_0", "run_1"}
    assert repository.claim_calls == [(2, 120.0)]


def test_run_once_drains_other_claimed_groups_before_propagating_an_unexpected_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    jobs = (
        AssessmentJob(run_id="run_blocked", turn_no=1, attempts=0, claim_version=1),
        AssessmentJob(run_id="run_broken", turn_no=1, attempts=0, claim_version=1),
        *(
            AssessmentJob(
                run_id=f"run_queued_{index}",
                turn_no=1,
                attempts=0,
                claim_version=1,
            )
            for index in range(8)
        ),
    )
    worker, _repository = _orchestration_worker(
        jobs,
        config=WorkerConfig(batch_size=len(jobs), max_in_flight=2),
    )
    blocked_started = threading.Event()
    broken = threading.Event()
    release_blocked = threading.Event()
    processed: list[str] = []
    lock = threading.Lock()

    def process(job: AssessmentJob) -> None:
        if job.run_id == "run_blocked":
            blocked_started.set()
            assert release_blocked.wait(timeout=2.0)
        elif job.run_id == "run_broken":
            assert blocked_started.wait(timeout=1.0)
            broken.set()
            raise RuntimeError("unexpected run-group failure")
        with lock:
            processed.append(job.run_id)

    monkeypatch.setattr(worker, "_process", process)
    errors: list[BaseException] = []

    def drive() -> None:
        try:
            worker.run_once()
        except BaseException as exc:  # noqa: BLE001 - 검증을 위해 호출 스레드로 옮긴다
            errors.append(exc)

    thread = threading.Thread(target=drive)
    thread.start()
    try:
        assert broken.wait(timeout=1.0)
        time.sleep(0.05)
    finally:
        release_blocked.set()
        thread.join(timeout=2.0)

    assert not thread.is_alive()
    assert {job.run_id for job in jobs if job.run_id != "run_broken"} == set(processed)
    assert len(errors) == 1
    assert str(errors[0]) == "unexpected run-group failure"


def test_run_once_drains_later_turns_in_a_run_before_propagating_an_unexpected_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    jobs = tuple(
        AssessmentJob(run_id="run_a", turn_no=turn_no, attempts=0, claim_version=1)
        for turn_no in range(1, 4)
    )
    worker, _repository = _orchestration_worker(
        jobs,
        config=WorkerConfig(batch_size=3, max_in_flight=1),
    )
    processed: list[int] = []

    def process(job: AssessmentJob) -> None:
        processed.append(job.turn_no)
        if job.turn_no == 1:
            raise RuntimeError("unexpected first-turn failure")

    monkeypatch.setattr(worker, "_process", process)

    with pytest.raises(RuntimeError, match="unexpected first-turn failure"):
        worker.run_once()

    assert processed == [1, 2, 3]


def test_worker_forever_emits_lifecycle_and_idle_heartbeat_without_claiming(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO)
    repository = InMemoryChapterRunRepository(clock=FakeClock())
    pipeline = TurnKeyedPipeline()
    store = _store(repository, pipeline)
    run_id = _open_run(store)
    store.send_message(run_id, _TURNS[0][0])
    worker = _worker(repository, pipeline)
    stop = threading.Event()
    stop.set()

    worker.run_forever(stop=stop)

    operational = _operational_payloads(caplog)
    assert [payload["event"] for payload in operational] == [
        "worker.started",
        "worker.heartbeat",
        "worker.stopped",
    ]
    assert operational[1] == {
        "schemaVersion": "rqc-ops-event-v1",
        "event": "worker.heartbeat",
        "role": "assessment",
        "inFlight": 0,
    }
    assert repository.pending_assessment_stats()[0] == 1


def test_blocked_assessor_emits_heartbeat_with_claimed_unfinished_count(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(assessment_loop, "STATS_LOG_INTERVAL_SECONDS", 0.01)
    entered = threading.Event()
    release = threading.Event()
    heartbeat_seen = threading.Event()

    class BlockingPipeline(TurnKeyedPipeline):
        def assess_turn(self, *, persona, prompt_input, **kwargs):
            entered.set()
            assert release.wait(timeout=2.0)
            return super().assess_turn(persona=persona, prompt_input=prompt_input, **kwargs)

    class HeartbeatCapture(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            try:
                payload = json.loads(record.getMessage())
            except (json.JSONDecodeError, TypeError):
                return
            if payload.get("event") == "worker.heartbeat" and payload.get("inFlight") == 1:
                heartbeat_seen.set()

    repository = InMemoryChapterRunRepository(clock=FakeClock())
    pipeline = BlockingPipeline()
    store = _store(repository, pipeline)
    run_id = _open_run(store)
    store.send_message(run_id, _TURNS[0][0])
    logger = logging.getLogger("relationship_quest_chat.assessment_worker")
    capture = HeartbeatCapture()
    prior_level = logger.level
    logger.setLevel(logging.INFO)
    logger.addHandler(capture)
    thread = threading.Thread(
        target=_worker(repository, pipeline).run_once,
        name="blocked-assessment-test",
    )
    thread.start()
    try:
        assert entered.wait(timeout=1.0)
        assert heartbeat_seen.wait(timeout=1.0)
    finally:
        release.set()
        thread.join(timeout=2.0)
        logger.removeHandler(capture)
        logger.setLevel(prior_level)

    assert not thread.is_alive()
    assert not any(item.name == "assessment-heartbeat" for item in threading.enumerate())


def test_out_of_order_jobs_project_contiguously() -> None:
    """턴 2를 먼저 처리해도 커서는 1이 반영될 때까지 전진하지 않는다."""

    clock = FakeClock()
    repository = InMemoryChapterRunRepository(clock=clock)
    pipeline = TurnKeyedPipeline()
    store = _store(repository, pipeline)
    run_id = _open_run(store)
    _send_turns(store, run_id, 2)

    # claim 순서 조작: 두 잡을 직접 집었다가 역순으로 풀어 준다(모킹 아님, 포트 호출).
    claimed = repository.claim_assessment_jobs(batch=2, lease_seconds=120.0)
    assert [job.turn_no for job in claimed] == [1, 2]
    repository.fail_assessment_job(
        run_id,
        1,
        retry_delay_seconds=60.0,
        claim_version=claimed[0].claim_version,
    )  # 1은 나중에
    repository.fail_assessment_job(
        run_id,
        2,
        retry_delay_seconds=0.0,
        claim_version=claimed[1].claim_version,
    )  # 2가 먼저

    worker = _worker(repository, pipeline)
    assert worker.run_once() == 1
    assert pipeline.assess_calls[0].current_user_message == _TURNS[1][0]
    dto = store.get(run_id)
    # 턴 2의 assessment는 저장됐지만 1이 없으므로 커서는 그대로다.
    assert dto["debug"]["assessedThroughTurn"] == 0
    assert dto["debug"]["pendingAssessmentTurns"] == [1, 2]

    clock.advance(61.0)
    assert worker.run_once() == 1
    dto = store.get(run_id)
    # 1이 도착하는 순간 1→2가 한 번에, 순서대로 반영된다.
    assert dto["debug"]["assessedThroughTurn"] == 2
    assert dto["debug"]["pendingAssessmentTurns"] == []
    assert len(pipeline.assess_calls) == 2


class _RacingRepository:
    """포트 위임 래퍼 — claimed record/fail 호출에 경합이나 lease loss를 끼운다.

    모킹이 아니라 **실제 저장소 두 개의 순서를 고정하는 장치**다. `on_first_record`는
    다른 워커가 먼저 쓰는 순간을, `record_error`는 그 결과로 돌아오는 거부를 재현한다.
    `fail_assessment_job` 호출을 기록하는 이유는 attempts가 늘었는지를 사설 필드가 아니라
    포트 호출로 보기 위해서다(CAS 재시도는 attempts를 늘리지 않아야 한다).
    """

    def __init__(
        self,
        inner,
        *,
        on_first_record=None,
        record_error=None,
        fail_error=None,
    ) -> None:
        self._inner = inner
        self._on_first_record = on_first_record
        self._record_error = record_error
        self._fail_error = fail_error
        self.record_calls = 0
        self.recorded_claim_versions: list[int] = []
        self.failed_jobs: list[tuple[str, int, float | None, int]] = []
        self.failed_claim_versions: list[int] = []

    def __getattr__(self, name):
        return getattr(self._inner, name)

    def record_claimed_assessment(self, run_id, *, turn_no, before, after, claim_version):
        self.record_calls += 1
        self.recorded_claim_versions.append(claim_version)
        if self.record_calls == 1:
            if self._record_error is not None:
                raise self._record_error
            if self._on_first_record is not None:
                self._on_first_record()
        return self._inner.record_claimed_assessment(
            run_id,
            turn_no=turn_no,
            before=before,
            after=after,
            claim_version=claim_version,
        )

    def fail_assessment_job(self, run_id, turn_no, *, retry_delay_seconds, claim_version):
        self.failed_jobs.append((run_id, turn_no, retry_delay_seconds, claim_version))
        self.failed_claim_versions.append(claim_version)
        if self._fail_error is not None:
            raise self._fail_error
        return self._inner.fail_assessment_job(
            run_id,
            turn_no,
            retry_delay_seconds=retry_delay_seconds,
            claim_version=claim_version,
        )


def _record_directly(repository, run_id: str, turn_no: int, user_message: str) -> None:
    """다른 워커가 이미 이 턴을 기록한 상태를 만든다(파이프라인과 같은 assessment)."""

    runtime = ChapterRuntime()
    before = repository.load_run(run_id).snapshot
    after = runtime.submit_assessment(
        before, turn_no=turn_no, assessment=_default_assessments()[user_message]
    )
    repository.record_assessment(run_id, turn_no=turn_no, before=before, after=after)


def test_record_short_circuits_when_the_submission_is_already_stored() -> None:
    """중복 배달: 이미 저장된 턴이면 다시 쓰지 않고 잡만 닫는다."""

    inner = InMemoryChapterRunRepository(clock=FakeClock())
    pipeline = TurnKeyedPipeline()
    store = _store(inner, pipeline)
    run_id = _open_run(store)
    store.send_message(run_id, _TURNS[0][0])
    _record_directly(inner, run_id, 1, _TURNS[0][0])

    repository = _RacingRepository(inner)
    assert _worker(repository, pipeline).run_once() == 1

    # 같은 payload의 claimed no-op이 현재 lease를 검증하면서 잡을 원자적으로 DONE으로 만든다.
    assert repository.record_calls == 1
    assert repository.recorded_claim_versions == [1]
    assert repository.failed_jobs == []
    assert inner.pending_assessment_stats() == (0, 0, None)
    assert store.get(run_id)["debug"]["assessedThroughTurn"] == 1


def test_record_fails_the_job_on_a_conflicting_assessment() -> None:
    """같은 멱등 키에 다른 payload — 다시 불러도 통과할 수 없으므로 즉시 FAILED."""

    inner = InMemoryChapterRunRepository(clock=FakeClock())
    pipeline = TurnKeyedPipeline()
    store = _store(inner, pipeline)
    run_id = _open_run(store)
    store.send_message(run_id, _TURNS[0][0])

    repository = _RacingRepository(
        inner, record_error=ConflictingAssessment("different payload for turn 1")
    )
    assert _worker(repository, pipeline).run_once() == 1

    assert repository.recorded_claim_versions == [1]
    assert repository.failed_jobs == [(run_id, 1, None, 1)]
    assert repository.failed_claim_versions == [1]
    assert inner.pending_assessment_stats() == (0, 1, None)
    assert store.get(run_id)["debug"]["assessedThroughTurn"] == 0


def test_record_reloads_and_retries_when_another_worker_wrote_first() -> None:
    """CAS 재시도 경로: 인접 턴을 든 워커가 먼저 써도 이 턴은 유실되지 않는다.

    수정 전에는 이 상황에서 CAS가 통과해 턴 2가 durable한 채 영원히 미투영으로 남았다.
    지금은 거부 → 재로드 → 재투영이라, 두 턴이 한꺼번에 반영된다.
    """

    inner = InMemoryChapterRunRepository(clock=FakeClock())
    pipeline = TurnKeyedPipeline()
    store = _store(inner, pipeline)
    run_id = _open_run(store)
    _send_turns(store, run_id, 2)

    repository = _RacingRepository(
        inner,
        # 워커 B가 턴 2를 먼저 쓴다 — 제출만 저장되고 커서는 그대로다.
        on_first_record=lambda: _record_directly(inner, run_id, 2, _TURNS[1][0]),
    )
    # batch=1이면 이 워커는 FIFO 선두인 턴 1만 집는다(워커 A 역할).
    worker = _worker(repository, pipeline, config=WorkerConfig(batch_size=1))
    assert worker.run_once() == 1

    assert store.get(run_id)["debug"]["assessedThroughTurn"] == 2
    assert store.get(run_id)["debug"]["pendingAssessmentTurns"] == []
    # 거부 1회 + 새 스냅샷 위 재기록 1회. provider는 다시 부르지 않았고 attempts도 그대로다.
    assert repository.record_calls == 2
    assert repository.recorded_claim_versions == [1, 1]
    assert len(pipeline.assess_calls) == 1
    assert repository.failed_jobs == []
    # 턴 1의 잡만 DONE이다(턴 2의 잡은 이 워커가 집지 않았다).
    assert inner.pending_assessment_stats()[:2] == (1, 0)


def test_failed_assessment_backoff_then_failed(caplog: pytest.LogCaptureFixture) -> None:
    """반복 실패는 backoff 재시도 뒤 FAILED — run은 barrier에서 멈추고 조용히 지나가지 않는다."""

    caplog.set_level(logging.INFO)
    clock = FakeClock()
    inner = InMemoryChapterRunRepository(clock=clock)
    repository = _RacingRepository(inner)
    pipeline = TurnKeyedPipeline(assess_error=assessment_stage_failure())
    store = _store(repository, pipeline)
    run_id = _open_run(store)
    store.send_message(run_id, _TURNS[0][0])

    worker = _worker(
        repository,
        pipeline,
        config=WorkerConfig(max_attempts=3, backoff_base_seconds=2.0),
    )

    assert worker.run_once() == 1  # 1회차 실패 → 2초 뒤 재시도
    assert worker.run_once() == 0  # backoff 중이라 아무것도 안 집힌다
    clock.advance(2.0)
    assert worker.run_once() == 1  # 2회차 실패 → 4초 뒤
    assert worker.run_once() == 0
    clock.advance(3.0)
    assert worker.run_once() == 0  # 아직 backoff(4초) 중
    clock.advance(1.0)
    assert worker.run_once() == 1  # 3회차 = max_attempts → FAILED

    assert worker.run_once() == 0
    assert len(pipeline.assess_calls) == 3
    assert repository.failed_claim_versions == [1, 2, 3]
    # FAILED 잡은 더 이상 PENDING이 아니고, 그 턴은 영원히 미반영으로 남는다.
    # 대기 집계는 0이지만 FAILED 건수로 남아 운영 신호가 사라지지 않는다.
    assert repository.pending_assessment_stats() == (0, 1, None)
    dto = store.get(run_id)
    assert dto["debug"]["assessedThroughTurn"] == 0
    assert dto["debug"]["pendingAssessmentTurns"] == [1]
    operational = _operational_payloads(caplog)
    assert [payload["event"] for payload in operational].count("assessment.retry") == 2
    terminal = [payload for payload in operational if payload["event"] == "assessment.failed"][-1]
    assert terminal["role"] == "assessment"
    assert terminal["runId"] == run_id
    assert terminal["failureKind"] == "unknown"
    assert [payload["event"] for payload in operational].count("provider.failed") == 3
    assert "invalid after repair" not in json.dumps(operational)


def test_local_pre_provider_failure_does_not_emit_provider_failed(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO)
    repository = _repository_with(_persisted_run())
    pipeline = TurnKeyedPipeline()
    worker = AssessmentWorker(
        repository=repository,
        pipeline_factory=ScriptedPipelineFactory(pipeline),
        content_source=_DATA_CONTENT_SOURCE,
    )

    assert worker.run_once() == 1

    operational = _operational_payloads(caplog)
    assert [payload for payload in operational if payload["event"] == "provider.failed"] == []
    assert pipeline.assess_calls == []
    assert repository.failed_claim_versions == [1]


def test_author_client_error_from_assess_turn_emits_sanitized_provider_failed(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO)
    private_exception = "private provider exception"
    repository = InMemoryChapterRunRepository(clock=FakeClock())
    pipeline = TurnKeyedPipeline(assess_error=AuthorClientError(private_exception))
    store = _store(repository, pipeline)
    run_id = _open_run(store)
    store.send_message(run_id, _TURNS[0][0])

    assert _worker(repository, pipeline).run_once() == 1

    provider_failed = [
        payload
        for payload in _operational_payloads(caplog)
        if payload["event"] == "provider.failed"
    ]
    assert len(provider_failed) == 1
    assert provider_failed[0]["role"] == "assessment"
    assert provider_failed[0]["runId"] == run_id
    assert provider_failed[0]["failureKind"] == "unknown"
    assert isinstance(provider_failed[0]["latencyMs"], int)
    assert private_exception not in json.dumps(provider_failed)


def test_stale_claim_during_record_stops_without_failure_mutation() -> None:
    """기록 fence에서 lease를 잃으면 같은 claim으로 fail/retry하지 않는다."""

    clock = FakeClock()
    inner = InMemoryChapterRunRepository(clock=clock)
    pipeline = TurnKeyedPipeline()
    store = _store(inner, pipeline)
    run_id = _open_run(store)
    store.send_message(run_id, _TURNS[0][0])
    repository = _RacingRepository(
        inner,
        record_error=StaleAssessmentClaim("lease moved to another worker"),
    )

    assert _worker(repository, pipeline).run_once() == 1

    assert repository.recorded_claim_versions == [1]
    assert repository.failed_jobs == []
    assert store.get(run_id)["debug"]["assessedThroughTurn"] == 0
    clock.advance(121.0)
    assert inner.recover_expired_leases() == 1


def test_stale_claim_during_failure_stops_without_retrying_mutation() -> None:
    """실패 전이 fence에서 lease를 잃어도 예외를 흘리거나 다시 mutate하지 않는다."""

    inner = InMemoryChapterRunRepository(clock=FakeClock())
    pipeline = TurnKeyedPipeline(assess_error=assessment_stage_failure())
    store = _store(inner, pipeline)
    run_id = _open_run(store)
    store.send_message(run_id, _TURNS[0][0])
    repository = _RacingRepository(
        inner,
        fail_error=StaleAssessmentClaim("lease moved to another worker"),
    )

    assert _worker(repository, pipeline).run_once() == 1

    assert repository.failed_jobs == [(run_id, 1, 2.0, 1)]
    assert repository.failed_claim_versions == [1]


def test_final_barrier_waits_then_settles() -> None:
    """제안 시 미처리 잡이 남아 있으면 워커가 비울 때까지 기다렸다가 정산한다."""

    repository = InMemoryChapterRunRepository(clock=FakeClock())
    pipeline = TurnKeyedPipeline()
    store = _store(repository, pipeline, final_barrier_timeout_seconds=10.0)
    run_id = _open_run(store)
    _send_turns(store, run_id, 4)
    assert store.get(run_id)["debug"]["assessedThroughTurn"] == 0

    worker = _worker(repository, pipeline)
    started = threading.Event()

    def drain() -> None:
        started.set()
        time.sleep(0.3)  # barrier가 실제로 기다리도록 늦게 시작한다
        worker.run_once()

    thread = threading.Thread(target=drain, name="test-worker")
    thread.start()
    started.wait(timeout=5.0)
    elapsed_at_start = time.monotonic()
    dto = store.send_message(run_id, _PROPOSAL)
    waited = time.monotonic() - elapsed_at_start
    thread.join(timeout=10.0)

    assert waited >= 0.3
    assert dto["settlement"]["outcome"] == "PASS"
    assert dto["chapter"]["status"] == "COMPLETED"
    assert dto["characterDialogue"] == _FINAL_LINE
    assert dto["debug"]["assessedThroughTurn"] == 4
    assert store.get(run_id)["settlement"]["metrics"]["prerequisiteSatisfied"] is True


def test_final_barrier_timeout_leaves_run_resolving_and_resumes() -> None:
    """워커가 없으면 정산하지 않고 재시도 가능한 timeout — 재요청은 barrier부터 재개한다."""

    repository = InMemoryChapterRunRepository(clock=FakeClock())
    pipeline = TurnKeyedPipeline()
    store = _store(repository, pipeline, final_barrier_timeout_seconds=0.5)
    run_id = _open_run(store)
    _send_turns(store, run_id, 4)

    with pytest.raises(AssessmentBarrierTimeout):
        store.send_message(run_id, _PROPOSAL)

    stranded = store.get(run_id)
    # 추정 state로 PASS시키지 않는다 — RESOLVING을 유지한 채 정산은 미완이다.
    assert stranded["chapter"]["status"] == ChapterStatus.RESOLVING.value
    assert stranded["settlement"] is None
    assert pipeline.final_calls == []

    _worker(repository, pipeline).run_once()
    # 재요청은 어떤 메시지든 상관없이 barrier 뒤부터 재개한다(제안은 다시 소비되지 않는다).
    resumed = store.send_message(run_id, "아직 거기 계세요?")

    assert resumed["settlement"]["outcome"] == "PASS"
    assert resumed["chapter"]["status"] == "COMPLETED"
    assert resumed["characterDialogue"] == _FINAL_LINE


def test_turn_budget_exhaustion_waits_for_finalize_after_assessment() -> None:
    """enqueue 경로도 턴 소진만으로는 정산하지 않는다 — barrier도 정산도 여기 없다.

    10번째 턴은 대사를 즉시 돌려주고(잡은 아직 안 돌았다) 입력만 닫는다. 워커가 그 턴까지
    project해도 상태는 RESOLVING·미정산으로 남아야 한다: 정산 결정은 api-server가 부르는
    `/finalize`의 것이고, 일반 턴은 그 앞에서 barrier를 기다리지도 않는다.
    """

    turns = tuple(
        (f"{index}번째 이야기를 들려드릴게요.", f"{index}번째 대답이에요.")
        for index in range(1, 11)
    )
    pipeline = TurnKeyedPipeline(
        dialogue={user: line for user, line in turns},
        assessments={
            user: simple_assessment("RESPECTFUL_CURIOSITY", RelationshipAxis.FAMILIARITY)
            for user, _ in turns
        },
    )
    repository = InMemoryChapterRunRepository(clock=FakeClock())
    store = _store(repository, pipeline, final_barrier_timeout_seconds=0.5)
    run_id = _open_run(store)
    worker = _worker(repository, pipeline, config=WorkerConfig(batch_size=16))
    for user_message, _ in turns[:9]:
        store.send_message(run_id, user_message)

    # 10번째 턴은 잡이 하나도 안 돈 상태에서도 barrier 없이 즉시 대사를 돌려준다.
    tenth = store.send_message(run_id, turns[9][0])

    assert tenth["characterDialogue"] == turns[9][1]
    assert tenth["chapter"]["status"] == ChapterStatus.RESOLVING.value
    assert tenth["settlement"] is None

    worker.run_once()

    snapshot = store.get(run_id)
    assert snapshot["chapter"]["status"] == "RESOLVING"
    assert snapshot["turn"] == {"used": 10, "remaining": 0, "maximum": 10}
    assert snapshot["settlement"] is None
    assert snapshot["debug"]["assessedThroughTurn"] == 10


class _BarrierTimeoutStore:
    """Legacy barrier double; async acceptance must not execute that barrier."""

    def __init__(self, *, turn_unchanged: bool = False) -> None:
        self._turn_unchanged = turn_unchanged

    def accept_message(
        self,
        run_id: str,
        user_message: str,
        *,
        user_id: str = DEFAULT_LOCAL_USER_ID,
        client_message_id: str | None = None,
        tts_client_id: str | None = None,
    ) -> dict:
        return {"runId": run_id, "generationJobId": "gen_1", "status": "GENERATING"}


def test_message_acceptance_does_not_enter_the_legacy_final_barrier(monkeypatch) -> None:
    monkeypatch.setattr(app_module, "_store", _BarrierTimeoutStore())
    client = TestClient(app_module.app)

    response = client.post(
        "/v1/runs/run_x/messages",
        json={"userMessage": _PROPOSAL, "clientMessageId": "cmid-final-barrier"},
    )

    assert response.status_code == 202
    assert response.json()["generationJobId"] == "gen_1"


def test_worker_crash_lease_recovery(caplog: pytest.LogCaptureFixture) -> None:
    """죽은 워커의 lease는 스윕이 회수하고 다른 워커가 같은 잡을 집는다."""

    caplog.set_level(logging.INFO)
    clock = FakeClock()
    repository = InMemoryChapterRunRepository(clock=clock)
    pipeline = TurnKeyedPipeline()
    store = _store(repository, pipeline)
    run_id = _open_run(store)
    store.send_message(run_id, _TURNS[0][0])

    # 워커 A가 잡을 집고 죽었다(complete/fail 없이 방치).
    crashed = repository.claim_assessment_jobs(batch=1, lease_seconds=120.0)
    assert [job.turn_no for job in crashed] == [1]

    worker_b = _worker(repository, pipeline, config=WorkerConfig(lease_seconds=120.0))
    assert worker_b.run_once() == 0  # lease가 살아 있는 동안은 아무도 못 집는다

    clock.advance(121.0)
    assert worker_b.run_once() == 1  # 스윕이 회수 → 재claim → 처리

    dto = store.get(run_id)
    assert dto["debug"]["assessedThroughTurn"] == 1
    # 임대 회수는 실패가 아니다 — attempts는 늘지 않았다.
    assert repository.pending_assessment_stats() == (0, 0, None)
    recovered = [
        payload
        for payload in _operational_payloads(caplog)
        if payload["event"] == "assessment.lease_recovered"
    ]
    assert recovered[-1]["count"] == 1


# ---------------------------------------------------------------------------
def test_worker_rebuilds_carryover_lineage_for_the_assessor() -> None:
    """워커도 계보를 복원한다 — ch2 assessment 프롬프트에 ch1 전사가 실려야 한다.

    store의 재수화(`_rehydrate`)와 달리 워커에는 프로세스-로컬 캐시가 없으므로, 계보는
    매번 저장소에서 다시 걷는다. 그 경로가 실제로 도는지는 ch2 assessor 입력으로만
    확인할 수 있다.
    """

    repository = InMemoryChapterRunRepository(clock=FakeClock())
    ch1_pipeline = TurnKeyedPipeline()
    ch2_pipeline = TurnKeyedPipeline(
        dialogue={"오늘 공연 정말 좋았어요.": "저도요. 2막이 특히 좋았어요."},
        assessments={
            "오늘 공연 정말 좋았어요.": simple_assessment(
                "THOUGHTFUL_SELF_DISCLOSURE", RelationshipAxis.TRUST
            )
        },
    )
    by_chapter = {
        chapter_content(ACTIVE_CHARACTER_UID, ACTIVE_CH1_UID).definition.chapter_key: ch1_pipeline,
        chapter_content(ACTIVE_CHARACTER_UID, ACTIVE_CH2_UID).definition.chapter_key: ch2_pipeline,
    }
    store = RunStore(
        pipeline_factory=ScriptedPipelineFactory(by_chapter=by_chapter),
        repository=repository,
        assessment_mode=ASSESSMENT_MODE_ENQUEUE,
        final_barrier_timeout_seconds=5.0,
    )
    worker = AssessmentWorker(
        repository=repository,
        pipeline_factory=ScriptedPipelineFactory(by_chapter=by_chapter),
        content_source=_DATA_CONTENT_SOURCE,
    )

    ch1_run_id = _open_run(store)
    _send_turns(store, ch1_run_id, 4)
    assert worker.run_once() == 4
    assert store.send_message(ch1_run_id, _PROPOSAL)["settlement"]["outcome"] == "PASS"

    ch2 = store.create(
        character_uid=ACTIVE_CHARACTER_UID,
        chapter_uid=ACTIVE_CH2_UID,
        carryover_from_run_id=ch1_run_id,
    )
    store.send_message(ch2["runId"], "오늘 공연 정말 좋았어요.")
    assert worker.run_once() == 1

    prior = ch2_pipeline.assess_calls[0].prior_chapter_transcripts
    assert [archive.chapter_uid for archive in prior] == [ACTIVE_CH1_UID]
    assert prior[0].messages[-1].content == _FINAL_LINE
    assert store.get(ch2["runId"])["debug"]["assessedThroughTurn"] == 1


def test_enqueue_mode_requires_database_url(monkeypatch) -> None:
    """인라인으로 조용히 강등하지 않는다 — 잘못된 배선은 기동 시 죽는다."""

    monkeypatch.setenv("RQC_ASSESSMENT_MODE", "enqueue")
    monkeypatch.delenv("RQC_DATABASE_URL", raising=False)

    with pytest.raises(RuntimeError, match="RQC_DATABASE_URL"):
        app_module._build_default_store()


_TTS_UNSET_WARNING = "RQC_TTS_BASE_URL is unset"


def _production_env(monkeypatch) -> None:
    """Minimum environment `validate_api()` accepts with RQC_ENV=production."""

    monkeypatch.setenv("RQC_ENV", "production")
    monkeypatch.setenv("RQC_DATABASE_URL", "postgresql+psycopg://rqc:secret@db/chat")
    monkeypatch.setenv("RQC_AUTH_MODE", "trusted-header")
    monkeypatch.setenv("RQC_INTERNAL_AUTH_TOKEN", "internal-token")
    monkeypatch.setenv("RQC_ASSESSMENT_MODE", "enqueue")
    monkeypatch.setenv("RQC_TEXT_ONLY_BETA", "true")
    monkeypatch.setenv("GEMINI_API_KEY", "not-a-real-key")
    monkeypatch.delenv("RQC_CORS_ORIGINS", raising=False)


def test_production_without_tts_base_url_warns_that_legacy_terminal_line_sends_nothing(
    monkeypatch, caplog
) -> None:
    """레거시 종단 대사는 worker가 아니라 API 프로세스가 발송한다 — worker에만 TTS
    환경을 준 배포는 그 대사가 조용히 무음이 된다. 기동 로그에 그 사실이 한 줄 남아야
    한다. 여기서 말하는 종단 대사는 `POST /messages`의 명시 제안 경로가 쓰는 것이며,
    정산 전용 `/finalize`는 애초에 발송할 대사를 만들지 않는다."""

    _production_env(monkeypatch)
    monkeypatch.delenv("RQC_TTS_BASE_URL", raising=False)

    with caplog.at_level(logging.WARNING, logger="relationship_quest_chat.adapters.http.app"):
        app_module._build_default_store()

    assert [record.message for record in caplog.records if _TTS_UNSET_WARNING in record.message]


def test_default_store_hands_the_tts_dispatch_mode_to_the_run_store(monkeypatch) -> None:
    """A legacy terminal line is spoken from the API process, so the mode must reach
    RunStore too — otherwise the worker and that in-process dispatch would disagree on
    how the channel is fed. (`/finalize` speaks nothing and is not the reason here.)"""
    from relationship_quest_chat.domain.turn_output import TtsDispatchMode

    monkeypatch.setenv("RQC_ENV", "development")
    monkeypatch.delenv("RQC_DATABASE_URL", raising=False)
    monkeypatch.delenv("RQC_ASSESSMENT_MODE", raising=False)
    monkeypatch.setenv("RQC_TTS_DISPATCH_MODE", "utterance")
    monkeypatch.setenv("RQC_GENERATED_SESSION_OPENING_ENABLED", "true")
    captured: dict[str, object] = {}

    def fake_store(*args, **kwargs):
        captured.update(kwargs)
        return object()

    monkeypatch.setattr(app_module, "RunStore", fake_store)

    app_module._build_default_store()

    assert captured["tts_dispatch_mode"] is TtsDispatchMode.UTTERANCE
    assert captured["generated_session_opening_enabled"] is True


def test_development_without_tts_base_url_stays_quiet(monkeypatch, caplog) -> None:
    """로컬 개발은 stub이 기본값이다 — 경고를 매 기동마다 찍어 무뎌지게 하지 않는다."""

    monkeypatch.setenv("RQC_ENV", "development")
    monkeypatch.delenv("RQC_DATABASE_URL", raising=False)
    monkeypatch.delenv("RQC_ASSESSMENT_MODE", raising=False)
    monkeypatch.delenv("RQC_TTS_BASE_URL", raising=False)

    with caplog.at_level(logging.WARNING, logger="relationship_quest_chat.adapters.http.app"):
        app_module._build_default_store()

    assert not [record.message for record in caplog.records if _TTS_UNSET_WARNING in record.message]


@pytest.mark.pg
def test_pg_enqueue_run_completes_through_worker(pg_clean) -> None:
    """종단 스모크 — 실제 `FOR UPDATE SKIP LOCKED` claim 경로로 4턴 → 제안 → barrier → PASS.

    브리프의 "3턴"을 4턴으로 읽는다: ch1 정산은 positive meaningful turn 4개를 요구하므로
    3턴으로는 PASS가 성립할 수 없다. 이 테스트가 고정하려는 것은 턴 수가 아니라 잡 등록 →
    워커 스레드 처리 → barrier → PASS completion 경로 전체다.
    """

    from tests.test_split_run_repository_contract import (
        postgres_contract_repository,
    )

    repository = postgres_contract_repository(pg_clean)
    pipeline = TurnKeyedPipeline()
    store = _store(repository, pipeline, final_barrier_timeout_seconds=20.0)
    run_id = _open_run(store)
    _send_turns(store, run_id, 4)
    assert store.get(run_id)["debug"]["assessedThroughTurn"] == 0
    assert repository.pending_assessment_stats()[0] == 4

    worker = _worker(repository, pipeline)
    stop = threading.Event()
    thread = threading.Thread(
        target=worker.run_forever, kwargs={"stop": stop}, name="test-pg-worker"
    )
    thread.start()
    try:
        dto = store.send_message(run_id, _PROPOSAL)
    finally:
        stop.set()
        thread.join(timeout=10.0)

    assert dto["settlement"]["outcome"] == "PASS"
    assert dto["chapter"]["status"] == "COMPLETED"
    assert dto["debug"]["assessedThroughTurn"] == 4
    assert repository.pending_assessment_stats() == (0, 0, None)


@pytest.mark.pg
@pytest.mark.parametrize("iteration", range(4))
def test_pg_two_workers_on_adjacent_turns_never_strand_a_submission(
    pg_clean, iteration: int
) -> None:
    """워커 두 개가 인접 턴을 동시에 처리해도 좌초가 남지 않는다.

    수정 전 결함의 실제 형태다 — 제출-only 기록은 커서를 옮기지 않으므로 커서 CAS만으로는
    낡은 스냅샷의 투영을 막지 못했고, 뒤 턴이 durable한 채 영원히 미투영으로 남았다.
    스케줄링에 의존하는 경합이라 몇 번 반복해서 돌린다.
    """

    from tests.test_split_run_repository_contract import (
        postgres_contract_repository,
    )

    repository = postgres_contract_repository(pg_clean)
    pipeline = TurnKeyedPipeline()
    store = _store(repository, pipeline)
    run_id = _open_run(store)
    _send_turns(store, run_id, 2)
    assert repository.pending_assessment_stats()[:2] == (2, 0)

    # batch=1이면 두 워커가 `SKIP LOCKED`로 서로 다른 턴을 하나씩 집는다.
    config = WorkerConfig(batch_size=1)
    workers = [_worker(repository, pipeline, config=config) for _ in range(2)]
    start = threading.Barrier(len(workers))
    errors: list[BaseException] = []

    def drive(worker) -> None:
        try:
            start.wait(timeout=5.0)
            worker.run_once()
        except BaseException as exc:  # noqa: BLE001 - 스레드 실패를 본 스레드로 옮긴다
            errors.append(exc)

    threads = [
        threading.Thread(target=drive, args=(worker,), name=f"test-pg-worker-{i}")
        for i, worker in enumerate(workers)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=20.0)
        assert not thread.is_alive()
    assert errors == []

    snapshot = repository.load_run(run_id).snapshot
    assert snapshot.assessed_through_turn == 2
    assert {s.turn_no for s in snapshot.assessment_submissions} == {1, 2}
    # 저장됐는데 투영되지 않은 제출이 없다 = wedge 없음.
    assert all(s.turn_no <= snapshot.assessed_through_turn for s in snapshot.assessment_submissions)
    assert repository.pending_assessment_stats() == (0, 0, None)


# ---------------------------------------------------------------------------
# §14-5 — pointer가 옮겨져도 pin된 run은 흔들리지 않는다 (Task 6b)
# ---------------------------------------------------------------------------


def _persisted_run(
    *,
    run_id: str = "run_pin_test",
    character_uid: UUID = ACTIVE_CHARACTER_UID,
    chapter_uid: UUID = ACTIVE_CH1_UID,
    content_revisions: dict[str, str] | None = None,
) -> PersistedRun:
    """턴 1이 이미 커밋된 최소 `PersistedRun` — `_pins`가 읽을 pin을 자유롭게 override한다."""

    # 계약/자산은 발행된 chapter_definition에서 얻는다. in-code `chapter_module` 레지스트리는
    # 레거시 3개 chapterUid만 알고 있어 승격된 팩에는 쓸 수 없고, 서빙도 이 경로를 쓴다.
    content = chapter_content(character_uid, chapter_uid)
    runtime = ChapterRuntime()
    snapshot = runtime.start(
        run_id,
        contract=content.contract,
        initial_state=content.definition.initial_state,
        assets=content.assets,
    )
    snapshot = runtime.commit_dialogue(
        snapshot, user_message=_TURNS[0][0], character_dialogue=_TURNS[0][1]
    )
    return PersistedRun(
        run_id=run_id,
        user_id=DEFAULT_LOCAL_USER_ID,
        quest_session_id="quest_pin_test",
        character_uid=character_uid,
        chapter_uid=chapter_uid,
        meeting_context=None,
        carryover_from_run_id=None,
        state_version=1,
        assessor_version="test",
        snapshot=snapshot,
        content_revisions=content_revisions or {},
    )


class _SingleJobRepository:
    """AssessmentWorker가 요구하는 최소 포트 표면 — 턴 1짜리 잡 하나만 claim된다.

    `record_claimed_assessment`는 이 테스트에서 도달하지 않는다 —
    `factory.make_calls`는 `pipeline_factory.make()` 호출 시점에 이미 채워지고,
    그 뒤 `ScriptedPipelineFactory()`(스크립트 없음)가 던지는 `AssertionError`는
    `_process`의 일반 예외 처리(`_backoff_or_fail`)가 삼킨다.
    """

    def __init__(self, persisted: PersistedRun) -> None:
        self._persisted = persisted
        self._job: AssessmentJob | None = AssessmentJob(
            run_id=persisted.run_id, turn_no=1, attempts=0, claim_version=1
        )
        self.failed_claim_versions: list[int] = []

    def recover_expired_leases(self) -> int:
        return 0

    def claim_assessment_jobs(
        self, *, batch: int, lease_seconds: float
    ) -> tuple[AssessmentJob, ...]:
        if self._job is None:
            return ()
        job, self._job = self._job, None
        return (job,)

    def load_run(self, run_id: str, *, user_id: str | None = None) -> PersistedRun:
        return self._persisted

    def fail_assessment_job(
        self,
        run_id: str,
        turn_no: int,
        *,
        retry_delay_seconds: float | None,
        claim_version: int,
    ) -> None:
        self.failed_claim_versions.append(claim_version)


def _repository_with(persisted: PersistedRun) -> _SingleJobRepository:
    return _SingleJobRepository(persisted)


def test_worker_uses_the_pinned_revisions_not_the_current_pointer() -> None:
    """§14-5 — pointer가 옮겨져도 진행 중 run의 assessment는 pin된 프로필로 만든다.

    `relationship_profile` pin을 **현재 ch1의 실제 pointer 값과 다른**
    (그러나 실존하는) revision으로 고정한다 — `quest`/`chapter_asset`은 실제 콘텐츠
    source로 해석돼야 하므로 진짜 값을 쓴다. pin이 같은 값이었다면 `_pins`가 pin을
    무시하고 quest에서 매번 새로 계산해도 값이 우연히 같아 테스트가 통과했을 것이다 —
    일부러 다른 값을 pin해 "pin을 실제로 읽는다"는 사실만 남긴다.
    """

    factory = ScriptedPipelineFactory()
    # 같은 활성 팩 안의 ch2 프로필 — 실존하지만 ch1의 현행 값과는 다르다.
    quest = quest_spec(ACTIVE_CHARACTER_UID)
    content = chapter_content(ACTIVE_CHARACTER_UID, ACTIVE_CH1_UID)
    other_profile_revision = quest.binding_for(ACTIVE_CH2_UID).profile_revision
    assert other_profile_revision != content.binding.profile_revision
    persisted = _persisted_run(
        content_revisions={
            "quest": quest.quest_revision,
            "chapter_definition": content.content_revisions["chapter_definition"],
            "relationship_profile": other_profile_revision,
            "chapter_asset": content.content_revisions["chapter_asset"],
        }
    )
    worker = AssessmentWorker(
        repository=_repository_with(persisted),
        pipeline_factory=factory,
        config=WorkerConfig(),
        content_source=_DATA_CONTENT_SOURCE,
    )

    worker.run_once()

    assert factory.make_calls[0]["profile_revision"] == other_profile_revision


def test_chat_worker_alias_package_is_gone() -> None:
    import importlib.util

    assert importlib.util.find_spec("relationship_quest_chat.chat_worker") is None
    assert importlib.util.find_spec("relationship_quest_chat.assessment_worker.loop") is not None
