# P01 인계: 정상 메시지 접수 통합

작성일 2026-09-12. 이 문서는 P01의 완료 보고이며 성능 판정이 아니다. 어떤 수치도 개선을 뜻하지 않는다.

## 저장소

| 저장소 | 경로 | P01 시작 SHA | P01 커밋 |
|---|---|---|---|
| Chat | `/Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat` | `129a4707` (P00) | 이 문서와 같은 커밋 |
| API | `/private/tmp/rqc-completion-progress-api-20260912` | `9dbaf24` (P00) | 아래 "되돌리기" 참조 |

Chat 저장소의 런타임 코드는 P01에서 바뀌지 않았다. 이 문서만 추가한다.

## 만든 것

`app/services/chat_stream/admission.py`에 `admit_bound_message(db, *, member_id, character_ref, body) -> BoundAdmission | None`을 만들었다. route가 이 service를 import하고 service는 route를 import하지 않는다.

```python
@dataclass(frozen=True, slots=True)
class BoundAdmission:
    binding: MessageBinding
    context: StreamContext
```

**계획과 다른 점 하나:** `BoundAdmission`에 `context`를 넣었다. 계획의 정의는 `binding`만 가지지만, route의 relay와 `enqueue_run` 경로가 해결된 character를 그대로 필요로 한다. 이것을 돌려주지 않으면 route가 context를 다시 계산하려고 세션을 한 번 더 열어야 하고, 그러면 이 작업의 목적이 사라진다. `MessageBinding`은 기존 `_TurnBinding`의 모든 필드를 그대로 가지며, route는 두 벌을 유지하지 않고 이 타입을 그대로 쓴다(`MessageBinding as _TurnBinding`).

### 빠른 경로가 하는 일

한 트랜잭션 안에서 기존 pair lock 순서 그대로 수행한다.

1. `resolve_stream_character` — 캐릭터 조회와 `chat_enabled` 게이트.
2. `lock_pair` — 이후 모든 검사가 이 잠금 아래에서 일어난다.
3. `get_or_create_stream_room` + flush.
4. `capture_admitted_call` — 활성 call을 `FOR UPDATE`로 잡고 `check_lifecycle_conflict`로 종료 요청을 확인한다.
5. intent의 `run_id`, `registered_run_identity`, session_request 검증.
6. `ChatStreamLedger.lookup` — client id 재사용 여부.
7. `ChatStreamLedger.admit` — unfinished-turn 한도, call 접수 장벽, fingerprint, turn INSERT.
8. `bind_admitted_run` — turn 잠금, 소유권·현재 상태 확인, `assert_generation_allowed`, `assert_call_admission_allowed`, run binding.

commit은 route가 한 번 한다. service는 flush만 쓴다.

### 언제 기존 경로로 되돌리는가

다음 경우 `None`을 돌려주고 route가 읽기 트랜잭션을 rollback한 뒤 기존 흐름을 처음부터 실행한다. **되돌리기 전에 turn 생성도, retry 상태 변경도 없다.**

| 조건 | 이유 |
|---|---|
| `chat_bound_run_admission_enabled`가 꺼짐 | 기존 플래그 계약을 그대로 지킨다. |
| 활성 call 없음 | 일반 스트림 메시지는 여전히 자기 run을 연다. |
| intent에 `run_id` 없음 | 미연결 call은 binding wait가 소유한다. |
| `registered_run_identity`가 None (affinity_base 없음) | legacy 행은 아직 Chat에서 기준선을 배운다. |
| session_request의 version/member/character/character_uid/stage_uid 불일치, idempotency key·요청 시각 없음 | legacy·불일치 binding의 판정과 오류는 기존 경로가 소유한다. |
| 같은 client id의 turn이 이미 있음 | retry·replay의 attempt 상한과 target pinning을 기존 경로가 그대로 처리한다. |
| 같은 client id에 다른 본문 | `ClientMessageIdReused`를 삼키지 않고 되돌린다. 기존 경로가 같은 409를 낸다. 읽기만 했으므로 되돌려도 달라지는 것이 없다. |
| opening | opening은 이 service를 부르지 않는다. 같은 id의 OPENING turn이 있으면 operation kind 불일치로 되돌린다. |
| 동시 INSERT에서 짐 | 이긴 요청이 turn을 소유한다. |

call이 닫혔거나 종료 intent가 있으면 되돌리지 않고 **기존 status/code로 거절한다**(`CALL_FINALIZATION_IN_PROGRESS` 409, 닫힌 run은 generation blocked). 이것은 fallback이 아니라 원래 경로와 같은 판정이다.

### route가 달라진 점

```python
admission = await _bound_admission(member_id=..., character_ref=..., body=body)
if admission is None:
    context = await _resolve_context(...)
    binding = await _admit_turn(...)
else:
    context, binding = admission.context, admission.binding
```

이후 흐름은 그대로다. `binding.created`가 True이므로 `_prepare_dispatch`는 세션을 열지 않고 즉시 돌아오고, `binding.run_id`가 있으므로 binding wait 블록과 미연결 재시도 블록은 조건에서 걸러진다.

**한 가지 판단:** 빠른 경로에서는 commit 뒤의 `_assert_generation_allowed` 추가 세션을 생략한다. 같은 장벽을 turn 생성·binding과 같은 트랜잭션에서 pair lock 아래 이미 평가했고, Chat이 턴을 받아들일 때 다시 검사하기 때문이다. 기존 경로의 그 호출도 commit 뒤에 일어나므로 "commit과 POST 사이에 end가 끼어드는" 경쟁을 닫지는 못했다. 즉 이 생략으로 잃는 것은 그 좁은 경쟁에서 `request_closed_reference_cleanup`을 즉시 예약하는 것뿐이고, 닫힌 참조는 기존 주기적 회수가 처리한다. 위험으로 아래에 남긴다.

## 보존한 검증

| 기존 검증 | 새 위치 |
|---|---|
| 캐릭터 존재·`chat_enabled` | `resolve_stream_character` (동일) |
| pair lock 순서 | `lock_pair` (동일, 이후 전부 이 잠금 아래) |
| 방 생성·소유 | `get_or_create_stream_room` (동일) |
| 활성 call 단일성·종료 요청 | `capture_admitted_call` (동일) |
| bound-run 플래그·session_request version/member/character/stage | `_session_request_matches` — 불일치는 오류가 아니라 fallback |
| client id 재사용·fingerprint | `ChatStreamLedger.lookup`/`admit` (동일) |
| unfinished-turn 한도 | `ChatStreamLedger.admit` (동일) |
| call 접수 장벽 | `assert_call_admission_allowed` (동일, `admit`과 `bind_admitted_run` 양쪽) |
| run 종료 장벽 | `bind_admitted_run` 안의 `assert_generation_allowed` |
| turn 현재 상태(첫 binding만 허용) | `bind_admitted_run` (동일) |
| retry 상한·target pinning·READY replay | 기존 경로 (fallback) |
| accepted identity commit | 기존 `_record_stream_accepted` (분리 유지) |

accepted 저장은 접수 트랜잭션과 분리된 채로 두었다. 접수 commit 1회 목표에 accepted commit과 인증 세션은 세지 않는다.

## 검증과 실제 결과

```bash
cd /private/tmp/rqc-completion-progress-api-20260912
FINALIZATION_TEST_DATABASE_URL=<일회용 loopback DSN> .venv/bin/python -m pytest \
    tests/test_message_admission.py tests/integration/test_message_admission_postgres.py \
    tests/test_internal_chat_stream.py tests/test_chat_stream_retry_race.py \
    tests/test_chat_stream_accepted_recovery.py -q                          # 118 passed
.venv/bin/python scripts/llmwiki validate                                    # passed
.venv/bin/python scripts/sync-agent-skills --check                           # synchronized
```

전체 시험을 같은 환경에서 두 번 돌렸다. 1회차는 `1,654 passed, 38 skipped, 1 failed`였고 실패는 `tests/test_call_finalization_worker.py::test_sweep_deadline_drains_current_db_work_before_lease_recovery[persist]` 하나였다. 단독 실행은 통과했고, 같은 명령의 2회차는 `1,655 passed, 38 skipped, 0 failed`였다. sweep 마감 시각에 의존하는 시간 기반 시험의 flake로 판정한다. 이번 변경은 finalization worker를 건드리지 않았다.

신규 회귀 시험은 수정 전에 실패한다(`app.services.chat_stream.admission` 모듈과 `_bound_admission` 헬퍼가 없어 import 단계에서 실패). 경쟁은 시간 지연이 아니라 `asyncio.Barrier`와 실제 PostgreSQL advisory lock으로 만든다.

### PostgreSQL 동시성 시험 (실제 DB, skip 아님)

| 시험 | 결과 |
|---|---|
| 같은 client id 두 요청을 같은 barrier에서 시작 | durable turn 1건, 진 쪽은 `None`으로 기존 경로에 넘긴다 |
| 접수 전에 end commit | 409로 거절, turn 0건 |
| 접수 commit 뒤에 end 도착 | 기존 turn 유지, 다음 메시지는 차단 |
| 닫힌 run | 거절, turn 0건 |
| 다른 pair의 pair lock | 열린 접수 트랜잭션과 무관하게 즉시 획득(전역 직렬화 없음), 같은 pair는 정상적으로 대기 |
| 네트워크 직전 연결 점유 | 접수 commit 뒤 pool checkout 0 |

route 레벨 시험은 P00 계측을 그대로 읽어 `bound_admission` 세션이 정확히 1개이고 commit 1회·rollback 0회이며 `resolve_context`·`admit_turn` 세션이 없음을 확인한다.

## 후속 작업에 넘기는 것

- **P02:** 접수 경로는 이제 정상 메시지 1건당 API 세션 1개를 쓴다. 완료 처리의 wake·claim은 이 작업이 건드리지 않았다.
- **P03:** foreground 세션 label이 줄었다. `bound_admission`(빠른 경로), `resolve_context`/`admit_turn`/`bind_run_lookup`/`bind_run_commit`/`prepare_dispatch`(기존 경로), `record_accepted`(공통)이다. 예산 분리는 이 label로 하면 된다.
- **P05:** 빠른 경로는 `chat_bound_run_admission_enabled`가 켜져야 동작한다. 측정 구성에서 이 플래그 상태를 기록해야 하며, 꺼진 상태의 측정은 이 작업의 효과를 포함하지 않는다.

## 남은 위험

- 빠른 경로는 활성 call + 이미 고정된 run + 새 client id에만 적용된다. 첫 메시지, 미연결 call, 재시도는 기존 경로 그대로이므로 세션 수가 줄지 않는다.
- commit 뒤 `_assert_generation_allowed` 생략으로 그 좁은 경쟁에서 닫힌 참조 회수 예약이 즉시 일어나지 않는다. 정확성은 Chat의 실행 시점 검사가 보존한다.
- `test_sweep_deadline_drains_current_db_work_before_lease_recovery[persist]`는 전체 실행에서 간헐적으로 실패한다. 2회차 전체 실행과 단독 실행은 통과했지만 마감 시각에 의존하는 이 시험은 부하가 걸린 기계에서 다시 실패할 수 있다. P05 부하 시험과 같은 기계에서 전체 시험을 돌릴 때 이 점을 감안해야 한다.
- `BoundAdmission.context`는 계획 문서의 정의보다 필드가 하나 많다. 후속 작업이 계획 문서만 읽고 구현하면 어긋난다.

## 되돌리기

route를 기존 흐름으로 되돌리려면 `stream_message`의 `_bound_admission` 분기와 `_assert_generation_allowed` 조건을 지우면 된다. 신규 durable schema는 없고 마이그레이션도 없다. `MessageBinding`/`message_binding`은 route에서 옮겨온 것이므로 되돌릴 때 route로 다시 옮기거나 import를 유지하면 된다.
