# 공략도 턴 칩 전달 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Phase A가 이미 계산하고 있는 공략도를 매 턴 사용자에게 도달시킨다 — 한 턴의 평가가 evidence 원장에 반영되는 순간 그 턴의 점수 변화량과 카테고리를 `assessment_ready` SSE 이벤트로 내보낸다.

**Architecture:** 새 수송을 만들지 않는다. 턴 칩은 이미 있는 durable 이벤트 테이블(`runtime.generation_events`)에 `assessment_ready`라는 새 `event_type` 행 하나로 들어가고, 이미 있는 `GET /v1/runs/{runId}/events` 재생 루프가 그 행을 SSE id와 함께 흘린다. 발행 시점은 assessment projection이 커서를 올린 직후이고, payload는 Phase A가 만들어 둔 `run_support.affinity_payload`와 지금까지 제품 호출 지점이 없던 `run_support.reaction`이 만든다. 평가 잡을 언제 만드는가(§8)는 Task 1에서 건드리지 않는다.

**Tech Stack:** Python 3.12, FastAPI/Starlette SSE, SQLAlchemy Core, PostgreSQL 16, pytest, uv.

**Spec:** [SDD 09](../../specs/09-affinity-progression-vocab-v3-parallel-assessor-sdd-v1.md) §7(API·이벤트)·§8(병렬 assessor)·§12(Phase B). 선행 계획은 [Phase A](2026-09-15-affinity-progression-phase-a.md).

## Repository Baseline

| 항목 | 값 |
|---|---|
| 저장소 | `/Users/johnhuh619/projects/relationship-quest-chat`, 브랜치 `codex/retire-session-head-shadow`, HEAD `7b4c525d` |
| Phase A 상태 | 완료·커밋됨. `domain/relationship/affinity.py`, `GateTable.affinity`, 어휘 v3, 활성 15챕터 발행, run·정산 DTO의 `affinity` 블록이 모두 들어가 있다. |
| 이미 있고 호출 지점이 없는 것 | `application/run_support.py:434 reaction(...)` — 단위 시험(`tests/application/test_run_query_affinity.py`)만 부른다. 이 계획의 Task 1이 첫 제품 호출 지점을 준다. |
| 이미 있고 쓰이는 것 | `application/run_support.py:541 affinity_payload(...)` — `application/run_query.py:209`가 run DTO에 싣는다. |
| 되돌려진 선행 시도 | `e68c4924`·`76aebdc3`·`7b4c525d`가 각각 `46273bb5`·`e1956a65`·`600a8a12`를 revert했다. **복원하지 않는다.** 다만 `git show 600a8a12`의 admission 회계 분석은 Task 2의 근거로 그대로 쓴다. |
| 유지된 선행 작업 | `b4c01b04`(`AssessmentPromptInput.character_dialogue`를 선택으로, `build_pending_assessment_prompt_input` 추가)와 `60d4874d`(대사 없는 입력에서 `topicEventCandidates` 비어 있음을 출력 계약으로 강제). Task 2는 이 둘 위에 선다. |
| 비 PostgreSQL 시험 | `uv run pytest -q -p no:cacheprovider` → 3 failed / 3466 passed / 548 skipped. 3건은 환경 문제이며 이 계획의 대상이 아니다: `tests/capacity/test_reconciliation_fault.py` 2건(폐기용 DB 가드 없음), `tests/architecture/test_hexagonal_boundaries.py` 1건(로컬 venv에 eval 배포판이 설치돼 있음). |
| PostgreSQL 레인 | 기본 스위트에 없다. `RQC_PG_TEST_ADMIN_URL=postgresql+psycopg://dokilabs:dokilabs-local@127.0.0.1:54329/postgres scripts/gate_postgres.sh`. `rqc_test_<random>` 폐기 DB 생성 → `alembic upgrade head` → `content_release publish`·`verify` → `pytest -m pg` → drop. 시험 선택 인자를 받지 않고 약 8분 걸린다. |
| PostgreSQL 레인의 기존 실패 | 이 기계의 PATH에 `pg_dump`가 없어 `test_head_schema_matches_metadata_and_reviewed_ddl`이 그 이유만으로 실패한다. 같은 시험의 `compare_metadata` 단계는 통과한다. |
| 지연 원자료 | `outputs/assessor-context-mode-compare-20260914/` — assessor 호출 지연 p50 약 2.4초(`analysis.md`: character p50 2389ms / scene p50 2460ms), 꼬리까지 2~9초. |

### 8분을 내지 않는 PostgreSQL 반복 루프

`scripts/postgres_gate.py`는 폐기 DB를 만든 뒤 자식 프로세스에 `RQC_PG_TEST_DATABASE`와 네 개의 URL(`RQC_DATABASE_URL`·`RQC_MIGRATION_DATABASE_URL`·`RQC_CONTENT_DATABASE_URL`·`RQC_ADMIN_DATABASE_URL`)을 같은 값으로 넘긴다. `tests/support/postgres.py:require_disposable_postgres_identity`는 그 다섯 값이 서로 맞고 이름이 `rqc_test_*`인지만 본다. 그래서 같은 환경을 손으로 한 번 만들어 두면 이후에는 시험만 골라 돌릴 수 있다.

```bash
# 한 번만: 폐기 DB를 만들고 스키마·콘텐츠를 채운다 (약 90초)
export RQC_AFFINITY_PG_DB="rqc_test_$(python -c 'import secrets;print(secrets.token_hex(6))')"
export RQC_PG_TEST_ADMIN_URL='postgresql+psycopg://dokilabs:dokilabs-local@127.0.0.1:54329/postgres'
psql "postgresql://dokilabs:dokilabs-local@127.0.0.1:54329/postgres" -c "CREATE DATABASE \"$RQC_AFFINITY_PG_DB\""
export RQC_PG_TEST_DATABASE="$RQC_AFFINITY_PG_DB"
export RQC_DATABASE_URL="postgresql+psycopg://dokilabs:dokilabs-local@127.0.0.1:54329/$RQC_AFFINITY_PG_DB"
export RQC_MIGRATION_DATABASE_URL="$RQC_DATABASE_URL"
export RQC_CONTENT_DATABASE_URL="$RQC_DATABASE_URL"
export RQC_ADMIN_DATABASE_URL="$RQC_DATABASE_URL"
uv run alembic upgrade head
uv run python -m scripts.db_ops.content_release publish

# 반복: 원하는 시험만 (수 초)
uv run pytest -q -m pg tests/adapters/storage/test_turn_output_repository_postgres.py -k assessment_ready

# 끝나면
psql "postgresql://dokilabs:dokilabs-local@127.0.0.1:54329/postgres" -c "DROP DATABASE \"$RQC_AFFINITY_PG_DB\""
```

이 루프는 반복용이다. 태스크를 닫기 전에는 `scripts/gate_postgres.sh`를 한 번 온전히 돌린다 — 되돌려진 시도가 회귀를 놓친 곳이 정확히 이 레인이다.

## 전제 정정 — SDD 09 §8.1은 사실이 아니다

SDD 09 §8.1은 "사용자는 대사 생성 + 평가 시간을 순차로 기다린다"고 적었다. 코드를 읽어 확인한 결과 **일반 턴에서 사용자는 평가를 기다리지 않는다.**

- `application/inline_generation.py`가 assessment에 닿는 곳은 `pending_assessment_count`를 읽는 백로그 입장 검사 한 곳뿐이다(271~277행). 대기가 아니라 거절 판정이다.
- `domain/turn_output.py`의 `GenerationEventType`은 `accepted`·`sentence`·`output_ready`·`failed` 넷이고 `TERMINAL_GENERATION_EVENTS`는 `output_ready`·`failed`다. 어디에도 평가 결과가 실리지 않는다.
- 평가를 실제로 기다리는 유일한 지점은 `application/chapter_close.py:414 await_assessment_barrier`이고, 이것은 챕터 정산에서만 돈다(477행). 매 턴이 아니다.
- assessment 워커는 `assessment_worker/loop.py`에서 독립적으로 폴링·투영한다.

그래서 §8의 발행 시점 이동이 실제로 사는 것은 **평가 결과가 약 1회 assessor 지연만큼 일찍 준비된다**는 것뿐이다. 측정된 값으로 2~9초다. 사용자를 풀어 주지 않는다 — 애초에 묶여 있지 않았다. 되돌려진 시도는 이 전제 위에서 마이그레이션·워커·저장소 경로를 함께 열었고, 그래서 과했다.

이 계획은 그 순서를 뒤집는다. 사용자에게 무언가가 보이게 만드는 일(Task 1)을 먼저 하고, 2~9초를 사는 일(Task 2)은 측정(Task 3)이 값을 증명한 뒤에만 한다.

## Global Constraints

- 이 계획은 **스키마를 바꾸지 않는다** — Task 2를 하기로 결정한 경우에만 마이그레이션이 하나 생긴다. Task 1과 Task 3은 마이그레이션이 없다.
- `runtime.generation_events.event_type`에는 CHECK 제약이 없다(`adapters/storage/postgres/schema.py:589-616`). 새 `event_type` 값을 쓰는 데 DDL이 필요하지 않다. `job_id`에는 `runtime.generation_jobs.job_id` FK가 있으므로 새 이벤트는 반드시 그 턴의 실제 generation job에 붙인다.
- `assessment_ready`의 payload에는 `attempt` 키를 넣지 않는다. `repository.generation_events_after`의 재생 필터가 `payload->>attempt IS NULL`인 행을 무조건 통과시키므로, 나중 재시도가 attempt를 올려도 이미 발행된 칩이 재생에서 사라지지 않는다.
- 인라인 POST 스트림의 프레임 집합은 이 계획에서 바뀌지 않는다(SDD 09 §7). `output_ready`가 같은 affinity payload를 함께 싣는 선택지는 평가가 대사보다 먼저 끝날 수 있게 된 뒤에야 의미가 있으므로 Task 2에 접어 둔다.
- Phase A가 고정한 계약은 손대지 않는다: `AffinityLedger.from_evidence`의 산술, `GateTable.affinity`, 정산 digest, 4축 `RelationshipEngine`.
- 공략도 게이트가 없는 계약(자유 통화, 아카이브 정의)에서는 `assessment_ready`를 아예 발행하지 않는다. 그런 run은 DTO의 `affinity`도 `null`이다.
- 커밋은 태스크가 만진 파일만 stage한다. `outputs/`와 무관한 untracked는 건드리지 않는다. push·배포는 이 계획에 없다.
- 각 태스크는 실패하는 시험을 먼저 쓰고 통과시킨다(superpowers:test-driven-development).

## 태스크 실행 순서

번호는 의존 순서가 아니라 범위 순서다. 실제로는 **Task 1 → Task 3(기준선) → 판단 → (필요하면) Task 2 → Task 3(비교)** 로 돈다. Task 3이 재는 값이 Task 2를 할지 말지를 정한다.

| Task | 한 줄 가치 | PostgreSQL 필요 |
|---|---|---|
| 1 | 턴을 치면 공략도가 얼마나 어느 카테고리로 움직였는지 그 자리에서 보인다. | 대부분 불필요(인메모리). 계약 시험 1건만 필요 |
| 2 | 그 칩이 2~9초 일찍 뜬다. | 필요 |
| 3 | 칩이 실제로 몇 초 뒤에 뜨는지 숫자로 안다. | 필요(실행 중인 스택) |

---

## Task 1: 턴 칩을 `assessment_ready` durable 이벤트로 내보낸다

**한 줄 가치:** 사용자가 한 턴을 치면 공략도가 얼마나, 어느 카테고리로 움직였는지 그 턴에 바로 본다.

**Files:**
- Modify: `src/relationship_quest_chat/application/run_support.py` (파일 끝에 `assessment_ready_payload` 추가)
- Modify: `src/relationship_quest_chat/ports/chapter_run_repository.py` (`publish_assessment_ready` 선언)
- Modify: `src/relationship_quest_chat/adapters/storage/postgres/repository.py` (`_insert_generation_event` 2614행 아래에 구현)
- Modify: `src/relationship_quest_chat/adapters/storage/in_memory.py` (같은 메서드의 인메모리 구현)
- Modify: `src/relationship_quest_chat/assessment_worker/loop.py` (`_project_batch`, 400~445행)
- Modify: `src/relationship_quest_chat/application/run_query.py` (`RunQuery.pending_assessment_count` 추가)
- Modify: `src/relationship_quest_chat/adapters/http/service.py` (`RunStore.pending_assessment_count` 통과 메서드, 267행 부근)
- Modify: `src/relationship_quest_chat/adapters/http/generation_sse.py` (`durable_generation_stream`, 224~260행)
- Modify: `docs/deployment/chat-svc-internal-api.md` (`GET /v1/runs/{runId}/events`의 이벤트 표)
- Test: `tests/application/test_assessment_ready_payload.py` (신규)
- Test: `tests/integration/inline_generation/test_assessment_ready_events.py` (신규)
- Test: `tests/adapters/storage/test_turn_output_repository_postgres.py` (기존 파일에 `pg` 시험 1건 추가)

**Interfaces:**
- Consumes (Phase A에서 이미 있음): `run_support.reaction(prev, state, assessment, *, turn_affinity, rules) -> dict`, `run_support.affinity_payload(snapshot) -> dict | None`, `run_support.affinity_ledger(snapshot) -> tuple[AffinityLedger, AffinityGate, AffinityRules] | None`.
- Produces:
  - `run_support.assessment_ready_payload(snapshot: ChapterSnapshot, *, turn_no: int, assessment: TurnAssessment) -> dict[str, Any] | None`
  - `ChapterRunRepository.publish_assessment_ready(run_id: str, *, turn_no: int, payload: Mapping[str, object]) -> TurnOutputEvent | None`
  - `RunQuery.pending_assessment_count(run_id: str, *, user_id: str) -> int`, `RunStore.pending_assessment_count(run_id: str, *, user_id: str) -> int`
  - SSE 이벤트 `assessment_ready`, payload `{"generationJobId", "runId", "turnNo", "affinity", "reaction"}`

- [ ] **Step 1: 실패 시험 — payload 조립**

`tests/application/test_assessment_ready_payload.py`를 만든다. 하니스는 `tests/application/test_run_query_affinity.py`가 쓰는 것과 같다 — `application_services(ScriptedPipeline(...))`로 실제 서비스를 돌리고 `services.handle.require(run_id).snapshot`을 읽는다.

```python
from relationship_quest_chat.application.run_support import assessment_ready_payload
from tests.support.affinity import PASSING_REASON_CYCLE
from tests.support.application_services import application_services
from tests.support.assessment_drain import drain_service_assessments
from tests.support.content import ACTIVE_CH1_UID, ACTIVE_CHARACTER_UID
from tests.support.free_chat_ids import (
    PARK_SERA_CHARACTER_UID,
    PARK_SERA_VIDEO_CALL_UID,
)
from tests.support.free_chat_journey import (
    completed_park_sera_playthrough,
    free_chat_store,
)
from tests.support.scripted_pipeline import (
    ScriptedPipeline,
    StubAssessment,
    StubDialogue,
    simple_assessment,
)

_FIRST_CODE, _FIRST_AXIS = PASSING_REASON_CYCLE[0]


def _one_turn_run():
    """공략도 게이트가 있는 ch1을 한 턴 돌리고 RunRecord를 돌려준다."""

    services = application_services(
        ScriptedPipeline(
            dialogue_script=[StubDialogue("대사 0")],
            assess_script=[StubAssessment(simple_assessment(_FIRST_CODE, _FIRST_AXIS))],
        )
    )
    run = services.journey.create(
        character_uid=ACTIVE_CHARACTER_UID, chapter_uid=ACTIVE_CH1_UID
    )
    services.turns.send_message(run["runId"], "사용자 말 0")
    drain_service_assessments(services)
    return services.handle.require(run["runId"])


def test_payload_carries_the_turn_chip_and_the_affinity_block() -> None:
    record = _one_turn_run()
    gate = record.snapshot.contract.gate_table.affinity

    payload = assessment_ready_payload(
        record.snapshot,
        turn_no=1,
        assessment=simple_assessment(_FIRST_CODE, _FIRST_AXIS),
    )

    assert payload["turnNo"] == 1
    assert payload["reaction"]["polarity"] == "POSITIVE"
    assert payload["reaction"]["turnTotal"] > 0
    # 첫 턴이라 누적 점수가 곧 이 턴의 변화량이다. 칩과 게이지가 같은 원장을 읽는다는
    # 것을 이 한 줄이 못 박는다.
    assert payload["affinity"]["score"] == payload["reaction"]["turnTotal"]
    assert payload["affinity"]["target"] == gate.target
    assert payload["reaction"]["category"] == payload["affinity"]["lastTurn"]["topCategory"]


def test_payload_is_none_without_an_affinity_gate() -> None:
    store = free_chat_store()
    completed_park_sera_playthrough(store)
    store._pipeline_factory.pipeline = ScriptedPipeline(
        dialogue_script=[StubDialogue("통화 대사")]
    )
    call = store.resume_or_create_session(
        PARK_SERA_CHARACTER_UID,
        PARK_SERA_VIDEO_CALL_UID,
        user_id="oauth-user",
        idempotency_key="call-1",
    )
    snapshot = store.handle.require(call["runId"]).snapshot

    assert assessment_ready_payload(
        snapshot, turn_no=1, assessment=simple_assessment(_FIRST_CODE, _FIRST_AXIS)
    ) is None


def test_payload_is_none_for_a_turn_the_ledger_has_not_scored() -> None:
    record = _one_turn_run()

    assert assessment_ready_payload(
        record.snapshot,
        turn_no=2,
        assessment=simple_assessment(_FIRST_CODE, _FIRST_AXIS),
    ) is None
```

`free_chat_store()`가 노출하는 handle 속성 이름은 `tests/support/free_chat_journey.py`에서 확인해 맞춘다. 통화 run을 읽을 수 없으면 `services.query.get(...)["affinity"] is None`인 run이면 무엇이든 된다 — 요지는 게이트가 없는 계약이다.

- [ ] **Step 2: 실패 확인**

Run: `uv run pytest -q tests/application/test_assessment_ready_payload.py`
Expected: FAIL — `ImportError: cannot import name 'assessment_ready_payload'`

- [ ] **Step 3: `assessment_ready_payload` 구현**

`src/relationship_quest_chat/application/run_support.py` 끝에 붙인다.

```python
def assessment_ready_payload(
    snapshot: ChapterSnapshot,
    *,
    turn_no: int,
    assessment: TurnAssessment,
) -> dict[str, Any] | None:
    """평가가 원장에 반영된 직후 그 턴 하나를 요약한 전달용 블록(SDD 09 §7).

    공략도 게이트가 없는 계약은 None이다 — 그런 run에는 보낼 칩이 없고 DTO의 affinity도
    null이다. reaction에 넘기는 prev가 빈 dict인 것은 생략이 아니라 계약이다: 게이트가 있는
    분기는 4축 변화 합을 읽지 않고 turn_affinity만 보며, 게이트가 없는 분기는 이 함수가
    이미 위에서 None으로 빠져나간 뒤라 도달하지 않는다.
    """

    resolved = affinity_ledger(snapshot)
    if resolved is None:
        return None
    _ledger, _gate, rules = resolved
    turn = next((item for item in _ledger.turns if item.turn_no == turn_no), None)
    if turn is None:
        return None
    return {
        "turnNo": turn_no,
        "affinity": affinity_payload(snapshot),
        "reaction": reaction(
            {}, snapshot.state, assessment, turn_affinity=turn, rules=rules
        ),
    }
```

- [ ] **Step 4: 통과 확인**

Run: `uv run pytest -q tests/application/test_assessment_ready_payload.py`
Expected: PASS (3 passed)

- [ ] **Step 5: 커밋**

```bash
git add src/relationship_quest_chat/application/run_support.py tests/application/test_assessment_ready_payload.py
git commit -m "feat(relationship): 턴 칩 전달용 payload 조립기를 추가하라"
```

- [ ] **Step 6: 실패 시험 — 저장소 발행(인메모리)**

`tests/adapters/storage/test_turn_output_repository_contract.py`에 두 건을 더한다. 이 파일은 인메모리와 PostgreSQL 어댑터를 같은 시험으로 돌리는 계약 파일이다.

```python
def test_publish_assessment_ready_is_replayable_and_not_terminal(repository, seeded_turn):
    event = repository.publish_assessment_ready(
        seeded_turn.run_id, turn_no=1, payload={"turnNo": 1, "affinity": None, "reaction": {}},
    )
    assert event is not None
    assert event.event_type == "assessment_ready"
    assert "attempt" not in event.payload
    replayed = repository.generation_events_after(seeded_turn.run_id, after_event_id=0)
    assert event.event_id in [item.event_id for item in replayed]


def test_publish_assessment_ready_is_idempotent_per_turn(repository, seeded_turn):
    first = repository.publish_assessment_ready(
        seeded_turn.run_id, turn_no=1, payload={"turnNo": 1, "affinity": None, "reaction": {}},
    )
    second = repository.publish_assessment_ready(
        seeded_turn.run_id, turn_no=1, payload={"turnNo": 1, "affinity": None, "reaction": {}},
    )
    assert first is not None
    assert second is None
```

- [ ] **Step 7: 실패 확인**

Run: `uv run pytest -q tests/adapters/storage/test_turn_output_repository_contract.py -k assessment_ready`
Expected: FAIL — `AttributeError: publish_assessment_ready`

- [ ] **Step 8: 포트에 선언한다**

`src/relationship_quest_chat/ports/chapter_run_repository.py`, `generation_events_after`(755행) 옆에 둔다.

```python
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
```

- [ ] **Step 9: PostgreSQL 어댑터에 구현한다**

`src/relationship_quest_chat/adapters/storage/postgres/repository.py`의 `_insert_generation_event`(2614행) 바로 아래.

```python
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
            return self._insert_generation_event(
                conn, job, "assessment_ready", dict(payload)
            )
```

`_insert_generation_event`는 `event_type`이 `accepted`·`output_ready`·`failed`일 때만 admission·receipt 분기를 타므로 `assessment_ready`는 순수 INSERT로 끝나고 `TurnOutputEvent`를 그대로 돌려준다.

- [ ] **Step 10: 인메모리 어댑터에 같은 값을 돌려주는 구현을 넣는다**

`src/relationship_quest_chat/adapters/storage/in_memory.py`의 `generation_events_after`(1756행) 옆. 이벤트 id는 기존 카운터(1793행 부근이 쓰는 것)를 그대로 쓴다.

```python
    def publish_assessment_ready(self, run_id, *, turn_no, payload):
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
        self._generation_event_id += 1
        event = TurnOutputEvent(
            event_id=self._generation_event_id,
            job_id=job.job_id,
            run_id=run_id,
            turn_no=turn_no,
            event_type="assessment_ready",
            payload=dict(payload),
        )
        self._generation_events.append(event)
        return event
```

필드 이름(`_generation_events`, `_generation_event_id`, `_generation_jobs`)은 1535·1756·1793행 주변의 실제 이름에 맞춘다. 다르면 그 이름을 쓴다.

- [ ] **Step 11: 통과 확인**

Run: `uv run pytest -q tests/adapters/storage/test_turn_output_repository_contract.py -k assessment_ready`
Expected: PASS (인메모리 4건, PostgreSQL 파라미터는 `pg` 마커라 여기서는 skip)

- [ ] **Step 12: 커밋**

```bash
git add src/relationship_quest_chat/ports/chapter_run_repository.py src/relationship_quest_chat/adapters/storage/postgres/repository.py src/relationship_quest_chat/adapters/storage/in_memory.py tests/adapters/storage/test_turn_output_repository_contract.py
git commit -m "feat(storage): assessment_ready durable event 발행 경로를 열어라"
```

- [ ] **Step 13: 실패 시험 — 투영이 칩을 발행한다**

`tests/integration/inline_generation/test_assessment_ready_events.py`를 만든다. 기존 인메모리 `RunStore` 하니스(`tests/integration/inline_generation/test_async_turn_output_api.py`의 픽스처)를 재사용한다.

```python
def test_projection_publishes_one_chip_for_the_assessed_turn(store, worker, gated_run):
    _commit_turn(store, gated_run, "오늘 그 전시 얘기 더 듣고 싶어요")
    _store_assessment_result(store, gated_run, turn_no=1, codes=["RESPECTFUL_CURIOSITY"])
    worker._project_batch()
    events = store.generation_events(gated_run.run_id, after_event_id=0)
    chips = [item for item in events if item.event_type == "assessment_ready"]
    assert len(chips) == 1
    assert chips[0].turn_no == 1
    assert chips[0].payload["reaction"]["category"] == "INTEREST"
    assert chips[0].payload["affinity"]["target"] == 50


def test_projection_publishes_nothing_for_a_run_without_an_affinity_gate(
    store, worker, ungated_run
):
    _commit_turn(store, ungated_run, "요즘 어떻게 지내요")
    _store_assessment_result(store, ungated_run, turn_no=1, codes=["RESPECTFUL_CURIOSITY"])
    worker._project_batch()
    events = store.generation_events(ungated_run.run_id, after_event_id=0)
    assert [item for item in events if item.event_type == "assessment_ready"] == []


def test_repeated_projection_sweeps_do_not_republish_the_same_chip(store, worker, gated_run):
    _commit_turn(store, gated_run, "오늘 그 전시 얘기 더 듣고 싶어요")
    _store_assessment_result(store, gated_run, turn_no=1, codes=["RESPECTFUL_CURIOSITY"])
    worker._project_batch()
    worker._project_batch()
    events = store.generation_events(gated_run.run_id, after_event_id=0)
    assert len([item for item in events if item.event_type == "assessment_ready"]) == 1
```

- [ ] **Step 14: 실패 확인**

Run: `uv run pytest -q tests/integration/inline_generation/test_assessment_ready_events.py`
Expected: FAIL — `chips`가 빈 목록이라 `len(chips) == 1`에서 AssertionError

- [ ] **Step 15: 워커의 투영 sweep에 발행을 붙인다**

`src/relationship_quest_chat/assessment_worker/loop.py`의 `_project_batch`. `apply` 클로저가 이미 `after` 스냅샷을 보므로 거기서 마지막으로 투영된 턴과 그 턴의 `TurnAssessment`를 함께 집는다.

```python
            def apply(persisted, results):
                nonlocal projection_lag, published
                after = project_assessment_results(persisted, results)
                projection_lag = len(after.dialogue_turns) - after.assessed_through_turn
                newest = after.assessed_through_turn
                if newest > persisted.snapshot.assessed_through_turn:
                    scored = next(
                        (item for item in results if item.turn_no == newest), None
                    )
                    if scored is not None:
                        published = (after, newest, scored.assessment)
                return after
```

그리고 `outcome`이 성공으로 돌아온 뒤, 같은 run 루프 안에서 발행한다.

```python
            if published is not None:
                after, turn_no, assessment = published
                payload = assessment_ready_payload(
                    after, turn_no=turn_no, assessment=assessment
                )
                if payload is not None:
                    # 투영 트랜잭션 바깥이다. 여기서 프로세스가 죽으면 칩 하나가 빠지고,
                    # 다음 sweep이 같은 턴을 다시 발행한다 — publish_assessment_ready가
                    # 턴당 한 번만 쓰므로 중복은 생기지 않는다. 점수 자체는 run DTO의
                    # affinity 블록에 언제나 남아 있어 빠진 칩이 값을 잃게 하지 않는다.
                    self._repository.publish_assessment_ready(
                        run_id, turn_no=turn_no, payload=payload
                    )
```

`published: tuple | None = None`을 run 루프 맨 앞에서 초기화하고, `from relationship_quest_chat.application.run_support import assessment_ready_payload`를 파일 상단 import에 더한다. `assessment_worker`가 `application`을 부르는 것은 기존 계층 규칙에 맞는다 — `loop.py`는 이미 `application.assessment_input`·`application.pipeline`을 import하고 있고, `tests/architecture/test_hexagonal_boundaries.py`가 막는 방향은 `application → adapters`와 `driven adapters → application`이다.

한 번의 sweep이 여러 턴을 한꺼번에 투영하면 칩은 가장 새 턴 하나만 나간다. 일반 턴에서는 한 번에 한 턴이고, 여러 턴이 밀린 경우는 워커가 뒤처졌을 때뿐이며 그때도 누적 점수는 run DTO가 이미 들고 있다. 이 한계를 시험으로 못 박는다(Step 16).

- [ ] **Step 16: 밀린 투영의 한계를 시험으로 고정한다**

```python
def test_batch_projection_publishes_one_chip_for_the_newest_turn(store, worker, gated_run):
    _commit_turn(store, gated_run, "전시 얘기 더 듣고 싶어요")
    _commit_turn(store, gated_run, "그 작가 좋아하세요?")
    _store_assessment_result(store, gated_run, turn_no=1, codes=["RESPECTFUL_CURIOSITY"])
    _store_assessment_result(store, gated_run, turn_no=2, codes=["SHARED_INTEREST"])
    worker._project_batch()
    chips = [
        item
        for item in store.generation_events(gated_run.run_id, after_event_id=0)
        if item.event_type == "assessment_ready"
    ]
    assert [item.turn_no for item in chips] == [2]
```

- [ ] **Step 17: 통과 확인**

Run: `uv run pytest -q tests/integration/inline_generation/test_assessment_ready_events.py`
Expected: PASS (4 passed)

- [ ] **Step 18: 커밋**

```bash
git add src/relationship_quest_chat/assessment_worker/loop.py tests/integration/inline_generation/test_assessment_ready_events.py
git commit -m "feat(assessment): 투영이 끝난 턴의 공략도 칩을 발행하라"
```

- [ ] **Step 19: 실패 시험 — SSE 재생과 스트림 수명**

같은 파일에 HTTP 계층 시험 네 건을 더한다. 기존 패턴은 `tests/integration/inline_generation/test_async_turn_output_api.py:1186 test_event_stream_replays_after_last_event_id`다.

```python
def test_assessment_ready_replays_after_last_event_id(client, headers, gated_run):
    chip = _publish_chip(gated_run, turn_no=1)
    response = client.get(
        f"/v1/runs/{gated_run.run_id}/events",
        headers={**headers, "Last-Event-ID": str(chip.event_id - 1)},
    )
    body = response.text
    assert f"id: {chip.event_id}" in body
    assert "event: assessment_ready" in body


def test_assessment_ready_before_output_ready_does_not_close_the_stream(
    client, headers, gated_run
):
    _publish_chip(gated_run, turn_no=1)
    _publish_output_ready(gated_run, turn_no=1)
    body = client.get(f"/v1/runs/{gated_run.run_id}/events", headers=headers).text
    assert body.index("event: assessment_ready") < body.index("event: output_ready")


def test_event_stream_waits_for_the_chip_after_output_ready(client, headers, gated_run):
    _publish_output_ready(gated_run, turn_no=1)
    _publish_chip_after(0.2, gated_run, turn_no=1)
    body = client.get(f"/v1/runs/{gated_run.run_id}/events", headers=headers).text
    assert "event: assessment_ready" in body


def test_event_stream_closes_at_output_ready_when_no_assessment_is_pending(
    client, headers, ungated_run
):
    _publish_output_ready(ungated_run, turn_no=1)
    body = client.get(f"/v1/runs/{ungated_run.run_id}/events", headers=headers).text
    assert "event: output_ready" in body
    assert "event: assessment_ready" not in body
```

`_publish_chip_after`는 짧게 자는 스레드에서 `publish_assessment_ready`를 부르는 헬퍼다. `ungated_run`은 `pending_assessment_count`가 0인 run(자유 통화)이라 유예 없이 닫혀야 한다.

- [ ] **Step 20: 실패 확인**

Run: `uv run pytest -q tests/integration/inline_generation/test_assessment_ready_events.py -k "stream or replay"`
Expected: FAIL — `test_event_stream_waits_for_the_chip_after_output_ready`가 실패한다. `output_ready`에서 스트림이 바로 닫히기 때문이다.

- [ ] **Step 21: 잔여 평가가 있을 때만 종단 뒤를 기다리게 한다**

`src/relationship_quest_chat/adapters/http/generation_sse.py`의 `durable_generation_stream`.

```python
async def durable_generation_stream(
    *,
    request: Request,
    store: RunStore,
    run_id: str,
    user_id: str,
    cursor: int,
    initial_events: tuple[TurnOutputEvent, ...],
    poll_seconds: float = 0.25,
    assessment_grace_seconds: float = 20.0,
) -> AsyncIterator[str]:
    pending = initial_events
    loop = asyncio.get_running_loop()
    last_keepalive = loop.time()
    grace_deadline: float | None = None
    while True:
        for event in pending:
            cursor = event.event_id
            yield generation_event_frame(event)
            # 종단 앞에 온 칩은 대사를 기다리는 스트림을 끊지 않는다. 종단 뒤
            # 유예 중에 온 칩만 스트림을 닫는다 — 그것이 이 연결이 기다리던 것이다.
            if event.event_type == "assessment_ready":
                if grace_deadline is not None:
                    return
                continue
            if closes_generation_stream(store, run_id, event, user_id=user_id):
                if grace_deadline is not None:
                    return
                outstanding = await asyncio.to_thread(
                    store.pending_assessment_count, run_id, user_id=user_id
                )
                if outstanding <= 0:
                    return
                grace_deadline = loop.time() + assessment_grace_seconds
        if await request.is_disconnected():
            return
        now = loop.time()
        if grace_deadline is not None and now >= grace_deadline:
            return
        if now - last_keepalive >= 10:
            yield ": keepalive\n\n"
            last_keepalive = now
        await asyncio.sleep(poll_seconds)
        pending = await asyncio.to_thread(
            store.generation_events,
            run_id,
            user_id=user_id,
            after_event_id=cursor,
        )
```

- [ ] **Step 22: `pending_assessment_count`를 조회 계층에 통과시킨다**

`src/relationship_quest_chat/application/run_query.py`의 `RunQuery`에:

```python
    def pending_assessment_count(self, run_id: str, *, user_id: str) -> int:
        self.require_owned_run(run_id, user_id=user_id)
        return self._repository.pending_assessment_count(run_id)
```

`src/relationship_quest_chat/adapters/http/service.py`의 `RunStore`에, `latest_generation_job`(276행) 옆에:

```python
    def pending_assessment_count(
        self, run_id: str, *, user_id: str = DEFAULT_LOCAL_USER_ID
    ) -> int:
        return self._query.pending_assessment_count(run_id, user_id=user_id)
```

`RunQuery`가 저장소를 들고 있는 속성 이름은 파일 상단에서 확인해 맞춘다.

- [ ] **Step 23: 통과 확인**

Run: `uv run pytest -q tests/integration/inline_generation/`
Expected: PASS. 기존 `test_get_event_stream_keeps_numeric_durable_ids_and_terminal_close`와 `test_get_replay_ignores_stale_failed_attempt_and_closes_on_current_ready`도 계속 통과해야 한다 — 그 run들은 `pending_assessment_count`가 0이라 유예에 들어가지 않는다. 0이 아니라면 그 시험의 픽스처가 평가 계약이 있는 run을 쓴다는 뜻이므로, 유예를 없애지 말고 그 시험에 `assessment_grace_seconds=0.0`을 넘긴다.

- [ ] **Step 24: PostgreSQL 계약 시험 1건**

`tests/adapters/storage/test_turn_output_repository_postgres.py`에 더한다. 실제 스키마에서 `event_type`에 CHECK가 없고 FK가 걸리는지, 재생 조인에 잡히는지를 확인하는 것이 목적이다.

```python
@pytest.mark.pg
def test_publish_assessment_ready_inserts_a_replayable_event(postgres_repository, pg_turn):
    event = postgres_repository.publish_assessment_ready(
        pg_turn.run_id,
        turn_no=1,
        payload={"turnNo": 1, "affinity": {"score": 7}, "reaction": {"category": "INTEREST"}},
    )
    assert event is not None and event.event_type == "assessment_ready"
    replayed = postgres_repository.generation_events_after(pg_turn.run_id, after_event_id=0)
    assert event.event_id in [item.event_id for item in replayed]
    assert postgres_repository.publish_assessment_ready(
        pg_turn.run_id, turn_no=1, payload={"turnNo": 1},
    ) is None
```

Run(빠른 루프): `uv run pytest -q -m pg tests/adapters/storage/test_turn_output_repository_postgres.py -k assessment_ready`
Expected: PASS (1 passed)

- [ ] **Step 25: 두 레인을 온전히 돌린다**

```bash
uv run pytest -q -p no:cacheprovider
RQC_PG_TEST_ADMIN_URL='postgresql+psycopg://dokilabs:dokilabs-local@127.0.0.1:54329/postgres' scripts/gate_postgres.sh
```

Expected: 비 PostgreSQL 레인은 기준선과 같은 3건만 실패한다(신규 실패 0). PostgreSQL 레인은 `pg_dump` 부재로 인한 `test_head_schema_matches_metadata_and_reviewed_ddl` 1건 외에 실패가 없다.

- [ ] **Step 26: 내부 API 문서를 고친다**

`docs/deployment/chat-svc-internal-api.md`의 `GET /v1/runs/{runId}/events` 절에 이벤트 행을 더한다.

```markdown
| `assessment_ready` | 있음(숫자) | `{ "generationJobId", "runId", "turnNo", "affinity", "reaction" }` | 그 턴의 평가가 evidence 원장에 반영된 뒤 한 번 발행된다. 공략도 게이트가 없는 계약에서는 발행되지 않는다. `output_ready`보다 먼저 올 수도 나중에 올 수도 있으므로 앱은 순서를 가정하지 않는다. 종단 이벤트가 아니라서 이 프레임이 스트림을 끊지 않는다. |
```

인라인 POST 스트림 절에는 "프레임 집합이 바뀌지 않는다"를 그대로 둔다.

- [ ] **Step 27: 커밋**

```bash
git add src/relationship_quest_chat/adapters/http/generation_sse.py src/relationship_quest_chat/adapters/http/service.py src/relationship_quest_chat/application/run_query.py tests/integration/inline_generation/test_assessment_ready_events.py tests/adapters/storage/test_turn_output_repository_postgres.py docs/deployment/chat-svc-internal-api.md
git commit -m "feat(api): 공략도 칩을 events 스트림으로 내보내라"
```

---

## Task 2 (선택): 사용자 메시지 접수 시점에 평가 잡을 만든다

**한 줄 가치:** 같은 칩이 2~9초 일찍 뜬다.

**이 태스크는 기본값이 "하지 않는다"이다.** Task 3이 잰 값이 아래 문턱을 넘을 때만 연다.

### 왜 선택인가

§전제 정정에서 확인했듯 사용자는 평가를 기다리지 않는다. 그러므로 이 변경이 사는 것은 칩이 뜨는 시각뿐이고, 그 폭은 assessor 한 번의 지연(p50 약 2.4초, 꼬리 9초)이다. 치르는 값은 아래와 같다.

### 마이그레이션 없이 되는가 — 안 된다

솔직한 답은 아니오다. 근거는 코드에 있다.

- `migrations/sql/0011_assessment_admission.sql`의 `assessment_admission_transfer`는 `runtime.assessment_jobs`의 **AFTER INSERT** 트리거이고, 잡 행이 나타나는 순간 admission 크레딧을 `RESERVED`에서 `ASSESSMENT`로 옮긴다. 즉 "잡이 생기는 시점 = 대사가 커밋된 시점"이 회계의 전제로 SQL 안에 박혀 있다.
- 같은 파일의 생성 실패 해제 경로는 `state='RESERVED'`인 행만 UPDATE한다. 잡이 대사보다 먼저 태어나면 크레딧은 이미 `ASSESSMENT`이므로 생성이 실패해도 풀리지 않는다 — 용량이 샌다.
- `migrations/sql/0020_assessment_counters.sql`의 `track_generation_admission`은 `assessment_run:<run_id>` 눈금이 3 이상이면 `ASSESSMENT_BACKLOG`를 올린다. 그 눈금은 `ASSESSMENT` 상태 크레딧만 센다. 이전이 한 턴 앞당겨지면 눈금도 한 턴 일찍 차서 사용자의 다음 턴이 막힌다.

세 가지 모두 plpgsql 함수 본문과 트리거 정의 안에 있다. 파이썬에서 우회할 수 있는 조건이 아니다. 되돌려진 `600a8a12`가 내린 결론도 같고, 그 결론은 옳았다: 이전의 방아쇠를 잡의 `status`가 아니라 전용 컬럼 `dialogue_committed_at`으로 옮겨야 한다. 상태로는 안 되는 이유는 워커가 커밋 전 잡을 집으면서 `status`를 `RUNNING`으로 덮기 때문이다.

### 마이그레이션의 크기

`600a8a12`가 만든 `migrations/sql/0022_parallel_assessment.sql`은 111행이었고 내용은 이렇다. 다시 해도 같은 크기다.

- `assessment_jobs`에 `client_message_id`·`dialogue_committed_at` 두 컬럼, `assessment_results`에 `client_message_id` 한 컬럼
- 기존 행 전부에 `dialogue_committed_at = created_at` 백필(모두 커밋된 턴의 잡이다)
- `ck_assessment_jobs_status`를 `PENDING_DIALOGUE`·`ORPHANED`를 포함하도록 교체, `PENDING_DIALOGUE`면 `client_message_id`가 있어야 한다는 CHECK 추가
- `(run_id, client_message_id)` 부분 유니크 인덱스, sweep 인덱스에서 `ORPHANED` 제외
- `track_assessment_admission`을 `dialogue_committed_at IS NULL`이면 아무것도 하지 않도록 교체. **본문은 0011이 아니라 0020의 판을 베껴야 한다** — 0011을 베끼면 0020이 넣은 크레딧 행 잠금이 조용히 사라져 회계가 경합으로 돌아간다.
- 롤링 배포 중 옛 바이너리가 `(run_id, turn_no)`만 INSERT할 때 그 행에 표식을 채우는 BEFORE INSERT 트리거. 이것이 없으면 `dialogue_committed_at IS NULL`이 두 가지 뜻을 갖게 된다.

여기에 저장소·워커 쪽이 더 붙는다(`46273bb5` 기준 약 400행): 발행·claim·결합·고아 처리 네 경로, 인메모리 어댑터의 같은 네 메서드, 결합 시 fingerprint 해제(커밋 뒤 입력에는 캐릭터 대사가 더해져 정당하게 달라지므로 풀지 않으면 재시도가 드리프트 검사에 영구히 막힌다), 그리고 head가 올라가므로 `scripts/db_ops/canary_reset.py`·`scripts/chat_restore_smoke.sh`·cutover 런북의 고정 head와 `tests/fixtures/postgres-schema.sql` 재생성.

### 판단 문턱

Task 3이 잰 `output_ready` → `assessment_ready` 간격의 p50이

- **3초 미만이면 하지 않는다.** 칩은 이미 대사 직후에 붙어 있고, 마이그레이션 한 건과 회계 경로 재작업의 값이 그만큼 나오지 않는다.
- **3초 이상 8초 미만이면 보류한다.** 앱 쪽(Phase C)이 칩을 어떻게 띄우는지 보고 다시 판단한다. 대사를 읽는 동안 뜨면 충분할 수 있다.
- **8초 이상이면 연다.** 그때는 사용자가 다음 턴을 치기 시작한 뒤에 칩이 오므로 피드백이 턴에 붙지 않는다.

### 여는 경우의 범위

**Files:**
- Create: `migrations/sql/00NN_parallel_assessment.sql`, `migrations/versions/00NN_parallel_assessment.py` (`00NN`은 그때의 head + 1)
- Modify: `src/relationship_quest_chat/adapters/storage/postgres/schema.py`, `.../postgres/repository.py`, `.../in_memory.py`, `src/relationship_quest_chat/ports/chapter_run_repository.py`, `src/relationship_quest_chat/application/turn_intake.py`, `src/relationship_quest_chat/assessment_worker/loop.py`
- Modify: `tests/fixtures/postgres-schema.sql`, `scripts/db_ops/canary_reset.py`, `scripts/chat_restore_smoke.sh`, `docs/runbooks/character-chapter-uid-cutover.md`, `docs/deployment/chat-svc-schema.md`
- Test: `tests/adapters/storage/test_parallel_assessment_migration.py`, `tests/adapters/storage/test_parallel_assessment_postgres.py`, `tests/adapters/storage/test_in_memory_parallel_assessment.py`

**시작하기 전에 반드시 읽을 것:** `git show 600a8a12`와 `git show 46273bb5`. 회계 분석과 결합 경로 설계가 거기 있다. 다시 도출하지 말고, 그렇다고 revert를 되돌리지도 말고, 읽은 뒤 새로 쓴다.

**PostgreSQL:** 필요하다. 마이그레이션·트리거 회계·claim 경로 전부 실 PostgreSQL에서만 검증된다.

**시험(모두 `pg` 마커):**
- `test_credit_stays_reserved_until_dialogue_commits` — 커밋 전 잡을 INSERT해도 `assessment_admission_credits.state`가 `RESERVED`이고 `assessment_run:<run_id>` 눈금이 오르지 않는다.
- `test_generation_failure_releases_a_precommit_job_credit` — 커밋 전 잡이 있는 상태에서 생성이 영구 실패하면 크레딧이 `RELEASED`가 된다(마이그레이션 전이라면 새던 경로).
- `test_next_turn_is_not_blocked_one_turn_early` — 연속 세 턴을 커밋 전 잡과 함께 진행해도 `ASSESSMENT_BACKLOG`가 나지 않는다.
- `test_assessment_before_dialogue_commit_is_joined_on_commit`, `test_assessment_after_dialogue_commit_applies_once`, `test_orphaned_assessment_reused_on_retry`, `test_finalize_barrier_excludes_pending_dialogue_jobs` (SDD 09 §11).
- `test_rolling_deploy_insert_without_marker_is_stamped_committed` — `(run_id, turn_no)`만 INSERT한 행의 `dialogue_committed_at`이 채워진다.

**이때 함께 닫는 것:** 평가가 대사보다 먼저 끝날 수 있게 되므로 SDD 09 §7의 선택 조항 — `output_ready` 시점에 이미 평가가 끝나 있으면 같은 payload를 `output_ready.affinity`에 함께 싣는다 — 이 비로소 의미를 갖는다. 그때 `commit_turn` 경로에서 결합된 결과가 있으면 `assessment_ready_payload`를 불러 `output_ready` payload에 더하고, `test_output_ready_carries_the_chip_when_the_assessment_already_landed`로 고정한다. Task 1에서 이 조항을 하지 않은 이유가 이것이다.

---

## Task 3: 칩이 실제로 몇 초 뒤에 뜨는지 잰다

**한 줄 가치:** 칩이 대사 뒤 몇 초에 뜨는지 숫자로 알고, 그 숫자로 Task 2를 할지 정한다.

**Files:**
- Create: `scripts/affinity/chip_latency_probe.py`
- Create: `outputs/affinity-chip-latency-<YYYYMMDD>/results.jsonl`, `.../report.md` (커밋하지 않는다)
- Test: `tests/scripts/test_chip_latency_probe.py` (신규)

**Interfaces:**
- Consumes: Task 1이 만든 SSE 이벤트 `assessment_ready`와 기존 `output_ready`.
- Produces: `scripts/affinity/chip_latency_probe.py`의 `summarize(samples: Sequence[Sample], *, label: str) -> Summary`, `Sample(run_id: str, turn_no: int, output_ready_at: float, assessment_ready_at: float | None, gap_ms: int | None)`, `Summary(label: str, count: int, p50_ms: int, p95_ms: int, max_ms: int, missing: int)`.

**PostgreSQL:** 필요하다. 실행 중인 chat-svc + PostgreSQL + 활성 콘텐츠를 상대로 돈다. 다만 `summarize`의 단위 시험은 필요 없다.

- [ ] **Step 1: 실패 시험 — 요약 계산**

```python
from scripts.affinity.chip_latency_probe import Sample, summarize


def test_summary_reports_percentiles_over_observed_gaps():
    samples = [
        Sample(run_id="r", turn_no=index, output_ready_at=0.0,
               assessment_ready_at=value / 1000, gap_ms=value)
        for index, value in enumerate([1000, 2000, 3000, 4000, 9000], start=1)
    ]
    summary = summarize(samples, label="baseline")
    assert summary.count == 5
    assert summary.p50_ms == 3000
    assert summary.p95_ms == 9000
    assert summary.missing == 0


def test_summary_counts_turns_whose_chip_never_arrived():
    samples = [
        Sample(run_id="r", turn_no=1, output_ready_at=0.0, assessment_ready_at=None, gap_ms=None),
        Sample(run_id="r", turn_no=2, output_ready_at=0.0, assessment_ready_at=2.0, gap_ms=2000),
    ]
    summary = summarize(samples, label="baseline")
    assert summary.count == 1
    assert summary.missing == 1
```

- [ ] **Step 2: 실패 확인**

Run: `uv run pytest -q tests/scripts/test_chip_latency_probe.py`
Expected: FAIL — `ModuleNotFoundError: scripts.affinity.chip_latency_probe`

- [ ] **Step 3: 프로브를 구현한다**

`scripts/affinity/chip_latency_probe.py`. 한 run을 열고 N턴을 순서대로 보내되, 매 턴마다 `GET /v1/runs/{runId}/events`를 `Last-Event-ID`로 이어 붙여 두 프레임의 도착 시각을 기록한다.

```python
"""활성 콘텐츠에서 대사 뒤 공략도 칩까지의 실제 간격을 잰다.

Task 2(평가 잡 발행 시점 이동)를 할지 말지를 정하는 숫자를 만든다. 그래서 같은
스크립트가 이동 전(--label baseline)과 이동 후(--label parallel) 두 번 돌고,
--compare가 두 결과 파일을 읽어 차이를 낸다. 재는 값은 SSE 프레임 두 개의 도착
시각 차이뿐이라 발행 시점이 바뀌어도 측정 방법은 그대로다.
"""

from __future__ import annotations

import argparse
import json
import time
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class Sample:
    run_id: str
    turn_no: int
    output_ready_at: float
    assessment_ready_at: float | None
    gap_ms: int | None


@dataclass(frozen=True, slots=True)
class Summary:
    label: str
    count: int
    p50_ms: int
    p95_ms: int
    max_ms: int
    missing: int


def summarize(samples: Sequence[Sample], *, label: str) -> Summary:
    gaps = sorted(item.gap_ms for item in samples if item.gap_ms is not None)
    missing = sum(1 for item in samples if item.gap_ms is None)
    if not gaps:
        return Summary(label=label, count=0, p50_ms=0, p95_ms=0, max_ms=0, missing=missing)

    def percentile(fraction: float) -> int:
        # 최근접 순위. 표본이 수십 개라 보간은 정확도를 더하지 않고 읽기만 어렵게 한다.
        index = max(0, min(len(gaps) - 1, round(fraction * len(gaps) + 0.5) - 1))
        return gaps[index]

    return Summary(
        label=label,
        count=len(gaps),
        p50_ms=percentile(0.50),
        p95_ms=percentile(0.95),
        max_ms=gaps[-1],
        missing=missing,
    )
```

수집 쪽(`collect`)은 `httpx`로 `POST /v1/runs/{runId}/messages`를 보내고, 같은 run의 `GET /v1/runs/{runId}/events`를 스트리밍으로 읽으며 `event: output_ready`와 `event: assessment_ready`의 `time.monotonic()`을 기록한다. `assessment_ready`가 유예(20초) 안에 오지 않으면 `gap_ms=None`으로 남긴다. 턴 텍스트는 `outputs/assessor-context-mode-compare-20260914/results-flash-3-6-minimal.jsonl`의 실제 세션 발화를 그대로 쓴다 — 새 대본을 지어내면 이유 코드 분포가 달라져 비교가 흔들린다.

- [ ] **Step 4: 통과 확인**

Run: `uv run pytest -q tests/scripts/test_chip_latency_probe.py`
Expected: PASS (2 passed)

- [ ] **Step 5: 커밋**

```bash
git add scripts/affinity/chip_latency_probe.py tests/scripts/test_chip_latency_probe.py
git commit -m "feat(scripts): 공략도 칩 도착 지연 프로브를 추가하라"
```

- [ ] **Step 6: 기준선을 잰다**

로컬 스택(chat-svc + PostgreSQL + 활성 콘텐츠)을 띄우고 활성 캐릭터 5명 × 각 1 run × 8턴을 돌린다.

```bash
uv run python -m scripts.affinity.chip_latency_probe \
  --base-url http://127.0.0.1:8080 --characters 5 --turns 8 \
  --label baseline --out outputs/affinity-chip-latency-$(date +%Y%m%d)
```

Expected: `results.jsonl` 40행과 `report.md`. `missing`이 0이 아니면 그것이 첫 번째 발견이다 — 지연이 아니라 전달이 안 되는 것이므로 Task 1로 돌아간다.

- [ ] **Step 7: 숫자를 읽고 Task 2를 판단한다**

`report.md`의 p50을 Task 2의 판단 문턱과 대조하고, 결론 한 줄을 `report.md` 맨 위에 적는다. 예: `p50 2.6s < 3s → Task 2 하지 않음. 칩은 이미 대사와 함께 붙어 있다.`

- [ ] **Step 8: (Task 2를 연 경우에만) 같은 측정을 다시 돌린다**

```bash
uv run python -m scripts.affinity.chip_latency_probe \
  --base-url http://127.0.0.1:8080 --characters 5 --turns 8 \
  --label parallel --out outputs/affinity-chip-latency-$(date +%Y%m%d)
uv run python -m scripts.affinity.chip_latency_probe --compare \
  outputs/affinity-chip-latency-$(date +%Y%m%d)
```

Expected: p50이 2초 이상 줄어든다. 줄지 않으면 Task 2는 값을 내지 못한 것이므로 그 사실을 `report.md`에 적고 되돌릴지 논의한다.

---

## 범위 밖

이 계획은 아래를 하지 않는다. 필요하면 각자의 계획으로 낸다.

- **캐릭터별 계수 표**(설계 §6.2), **api-svc 원장 교체**(ADR-0017), **앱 게이지·칩 UI**. 전부 SDD 09 §12의 Phase C이고, 콘텐츠 팀 확정과 api-svc ADR 승인이 선행 조건이다. 현재 활성 15챕터는 계수 1.0으로 발행돼 있고 그대로 둔다.
- **골든 v6.0.0 재고정**과 `settlement_rule_set_version=affinity-settlement-rules-v1`·`metric_catalog_version=affinity-metrics-v6` 문자열 반영. eval-svc 재고정 작업에 속한다.
- **SDD 09 §8.4 `personaSlice` 실험**. assessor 문맥 조각을 넣을지는 `scripts/assessor_context_mode_compare.py`의 세 변형 비교로 따로 정한다. 칩 전달과 독립이다.
- **magnitude 신호 복구**와 4축 `RelationshipEngine` 제거 여부(SDD 09 §13).

## SDD 09에 남길 정정

§8.1의 "사용자는 대사 생성 + 평가 시간을 순차로 기다린다"는 사실이 아니다. Task 1을 닫을 때 SDD 09에 한 줄 정정을 남긴다 — 평가는 이미 writer와 독립으로 돌고, 턴 단위로 기다리는 지점은 없으며, §8이 사는 것은 결과 준비 시각뿐이라는 것. §12의 "B는 A 위에서만 의미가 있다"도 함께 고친다: 칩 전달(Task 1)은 §8 없이 성립하고, §8은 그 위의 선택적 지연 개선이다.
