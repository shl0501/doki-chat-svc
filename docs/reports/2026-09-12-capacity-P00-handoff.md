# P00 인계: 경계 계측과 결정적 재현

작성일 2026-09-12. 이 문서는 P00의 완료 보고이며 성능 판정이 아니다. 어떤 수치도 개선을 뜻하지 않는다.

## 저장소와 되돌릴 지점

| 저장소 | 경로 | P00 시작 SHA | P00 커밋 |
|---|---|---|---|
| Chat | `/Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat` | `a0f2c5d14931557e847f5efc697c0b1416170e54` | 아래 "되돌리기" 참조 |
| API | `/private/tmp/rqc-completion-progress-api-20260912` | `3e6249a8d5f0ea157c5d205037d2cc0fc4b3c984` | 아래 "되돌리기" 참조 |

Chat의 동결 시작점은 공통 설계의 `556363ff`이고 현재 HEAD `a0f2c5d1`은 그 위의 문서 커밋 하나뿐이다(코드 차이 없음). 측정 당시 소스 `cddfe56e`와 시작점 사이도 문서 커밋뿐이다. API 작업 트리는 동결 SHA 그대로였고 dirty 파일이 없었다. 두 경로 모두 살아 있어 복원은 필요하지 않았다.

Chat 저장소에는 이 작업 이전부터 미관련 dirty 파일(문서 2건, 추적되지 않는 `outputs/` 산출물 다수)이 있었고 그대로 두었다. 자기 파일만 stage했다.

## 만든 것

### 단계 이벤트 계약 (Task 1)

두 저장소가 같은 레코드 계약을 쓴다. `role`만 다르고 `correlation_id`는 두 프로세스가 공유하는 `X-Request-Id`다.

```json
{"schema_version":1,"event":"admission_phase","role":"api","phase":"admission_tx","correlation_id":"fixture-turn","attempt":1,"started_ns":100,"ended_ns":200,"outcome":"ok"}
```

진입에서 `admission_phase_open`, 종료에서 `admission_phase`를 정확히 한 번 남긴다. 종료 레코드만 두면 취소로 사라진 구간이 자료에서 아예 보이지 않으므로 open 레코드를 함께 남겨 "종료 누락"으로 보이게 했다. 이것이 계획의 fixture가 요구한 "누락 종료 1건"을 표현하는 방법이다.

- API 단계: `context`, `admission_tx`, `upstream_headers`, `accepted_commit`. 네 단계는 서로 중첩하지 않는 형제 구간이라 합산할 수 있다.
- Chat 단계: `admission_tx`, `provider_wait`, `provider_run`. 역시 형제 구간이다.
- `admission_db_session`(API)과 `admission_db_call`(Chat)은 위 단계의 **자식**이다. 보고서의 `phase_parents`가 이 관계를 명시하고 집계기는 자식을 부모 합계에 넣지 않는다.
- `outcome`은 `ok`·`error`·`timeout`·`cancelled`·`rejected`만 쓴다.

turn id가 생기기 전에는 기존 request correlation을 그대로 쓰고, 생긴 뒤에는 `admission_link` 레코드로 request→turn→job/attempt를 잇는다. 없는 id를 만들어 맞추지 않는다. 결합되지 않은 구간은 `"unbound"`로 남고 다른 요청의 id를 빌리지 않는다.

기존 sink 재사용 여부를 먼저 확인했다. `completion_phase_diagnostics`와 `receipt_diagnostics`는 "identity를 저장하지 않는다"를 계약으로 삼는 집계 전용 sink라서 "어느 요청의 수초인가"를 답할 수 없다. 그래서 새 sink를 만들되 같은 모양(유한 버퍼·프로세스 로컬·payload 없음)을 따랐고, 대화 내용·SQL 파라미터·DSN·헤더는 넣지 않는다.

요청 경로는 디스크를 만지지 않는다. 레코드는 20,000칸 링 버퍼에만 쌓이고, 파일 쓰기는 종료 시 `ADMISSION_PHASE_LOG`가 설정됐을 때 한 번 drain한다. 버퍼가 가득 차면 drop을 세고, drop이 1건이라도 있으면 축약 보고서의 무결성 게이트가 실패한다.

### 잠금과 연결 점유 분리 (Task 2)

- API: `admission_phases.db_session()`이 세션 하나마다 pool 획득 대기(`started→acquired`)와 checkout→checkin 점유(`acquired→released`)를 **따로** 남기고 commit/rollback 횟수를 센다. SQLAlchemy pool/connection 이벤트로 읽으므로 호출부에서 추가 질의를 하지 않는다. 네트워크 대기는 세션 밖에서 일어나므로 점유 시간에 들어가지 않는다(`_bind_run`의 chat-svc 호출이 두 세션 사이에 있는 구조를 그대로 유지했다).
- 계측이 기동을 막지 않는다. 이벤트를 지원하지 않는 engine 대체물에는 listener를 붙이지 않고 `pool_instrumented: false`로 보고한다(기존 lifespan 시험의 stub engine이 이 경로를 탄다).
- Chat: `start_generation_attempt`, `require_generation_eligible`, `generation_job_for_message`, `pending_assessment_count`, `assessment_admission_replaces_legacy`에 `admission_db_call` 구간을 붙였다. 이 다섯 개가 정상 접수 한 건이 쓰는 저장소 왕복이다.
- 관측용 연결은 애플리케이션 pool을 쓰지 않는다. `lock_probe`는 자기 연결 3개(blocker·waiter·observer)를 열고, 이 연결은 호스트 연결 총예산에 포함해서 센다.

### 실제 PostgreSQL 잠금 재현

`scripts/capacity/db_timing.py`의 `lock_probe`는 barrier로 순서를 고정해 같은 key 두 개와 다른 key 두 개를 각각 실행한다. 시간 지연으로 경쟁을 흉내내지 않는다. 실제 PostgreSQL 16(일회용 loopback 컨테이너)에서 얻은 결과다.

| 시나리오 | blocked | wait_event | 대기 lock | blocker 트랜잭션 나이 |
|---|---|---|---|---|
| row, 같은 key | true | `Lock`/`transactionid` | `transactionid` ShareLock, blocking pid 1개 | 0.310s |
| row, 다른 key | false | `Client`/`ClientRead` | 없음, blocking pid 0개 | 없음 |
| advisory, 같은 key | true | `Lock`/`advisory` | `advisory` ExclusiveLock, objid `1576305195` | 0.317s |
| advisory, 다른 key | false | `Client`/`ClientRead` | 없음, blocking pid 0개 | 없음 |

이것은 계측 도구가 blocking을 실제로 잡아낸다는 증거이지, 운영 지연의 원인 판정이 아니다. probe는 harness 전용 key(`capacity_fixture.lock_probe`)를 쓰고 애플리케이션 행·SQL 파라미터·사용자 텍스트를 읽지 않는다. `observe_blocked_session`은 `pg_blocking_pids` 개수, wait event, locktype/mode/key, blocker 트랜잭션 나이만 투영하고 질의문은 투영하지 않는다.

**아직 재현하지 못한 것:** 현행 관측의 Chat DB lock 대기 세션 평균 상승(0.58 → 5.14)이 어떤 애플리케이션 key에서 생기는지는 이 probe만으로 확정되지 않았다. 전역 잠금 가설은 **미확정**으로 P04에 넘긴다. P04는 같은 `lock_probe`/`observe_blocked_session`을 실제 Chat 잠금 key에 겨눠서 판정하면 된다.

### 오프라인 집계 계약 (Task 3)

`scripts/capacity/completion_measurement_report.py`의 `summarize_admission_phases()`가 JSONL을 축약한다. `artifact_summary`가 산출물 디렉터리의 `admission-phases.jsonl`을 자동으로 읽는다.

- 단계별로 `duration_ms`(nearest-rank), `sample_count`, `missing_count`, `invalid_count`, 오류 종류별 내역, outcome 분포를 낸다.
- 누락 종료는 0ms 표본이 되지 않는다. 중복 종료·고아 종료·음수 구간·attempt 불일치는 표본이 아니라 집계 오류로 센다.
- pool 획득 대기와 점유는 `db_sessions`에서 별도 지표로 낸다. 연결을 못 잡은 세션은 `never_acquired`로 세고 대기 표본을 만들지 않는다.
- 프로세스 사이 구간을 빼지 않는다. `started_ns`/`ended_ns`는 프로세스 로컬 monotonic이므로 role별로만 계산하고, 프로세스 사이는 correlation id로만 잇는다. 보고서의 `time_axis` 문장이 이를 못박는다.

계획이 요구한 fixture(10ms·30ms 두 구간, 누락 종료 1건, 다른 attempt 1건)는 nearest-rank p95 30ms, 유효 표본 2, 누락 1, 무효 1을 낸다.

## 검증과 실제 결과

```bash
cd /private/tmp/rqc-completion-progress-api-20260912
.venv/bin/python -m pytest tests/test_admission_phase_diagnostics.py tests/test_completion_phase_diagnostics.py -q   # 23 passed
.venv/bin/python -m pytest tests/test_conversation_stream_api.py tests/test_conversation_stream_integration.py \
    tests/test_conversation_stream_concurrency.py tests/test_opening_stream.py tests/test_chat_stream_lifespan.py \
    tests/test_admission_phase_diagnostics.py tests/test_completion_phase_diagnostics.py \
    tests/test_receipt_phase_diagnostics.py -q                                                                      # 197 passed
.venv/bin/python scripts/llmwiki validate                                                                            # passed (기존 WARNING만)
.venv/bin/python scripts/sync-agent-skills --check                                                                   # synchronized
```

```bash
cd /Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat
.venv/bin/python -m pytest tests/capacity/test_admission_phase_report.py tests/capacity/test_completion_measurement.py -q   # 38 passed
RQC_LOCK_PROBE_DSN=<일회용 loopback DSN> .venv/bin/python -m pytest tests/capacity/test_lock_probe.py -q                    # 4 passed (실제 PG)
.venv/bin/python -m pytest tests/integration/inline_generation tests/adapters -q                                            # 769 passed, 320 skipped
```

신규 회귀 시험은 수정 전에 실패한다. 계측 모듈과 집계 함수가 없어 import 단계에서 실패하고, 경로 배선 시험(`test_admission_route_helpers_emit_their_phases`)은 단계 레코드가 없어 실패한다. 경쟁은 시간 지연이 아니라 실제 DB 잠금과 `asyncio.Event` barrier로 만든다.

Chat의 320 skip은 `RQC_DATABASE_URL` 없이 도는 PG 시험이다. **skip은 통과로 세지 않았다.** 이 중 저장소 계약 시험은 P01에서 실제 PG로 돌려야 한다. API 전체 시험과 Chat 전체 시험은 아직 이 세션에서 기준 SHA 재현을 하지 않았으므로, 공통 설계가 적어둔 과거 숫자(API 1,652건, Chat 12건 실패)를 현재 결과로 재사용하지 않는다.

## 후속 작업에 넘기는 것

- **P01 (정상 접수 통합):** 정상 메시지 한 건의 접수 세션 목록과 잠금 순서. API는 `resolve_context` → `admit_turn` → (`bind_run_lookup` → 원격 호출 → `bind_run_commit`) → `prepare_dispatch` → `record_accepted`로 최소 4개, 미결합 run이면 6개의 세션을 연다. `prepare_dispatch`는 `lock_pair` 뒤 `lock_terminal` 순서로 잡는다. Chat은 `generation_job_for_message` → `require_generation_eligible` → `pending_assessment_count` → `assessment_admission_replaces_legacy` → `start_generation_attempt`로 5회 왕복한다. 보고서의 `session_order`가 실행 순서를 그대로 센다. 통합 후에도 **접수 소유권·중복 방지·종료 장벽 검증을 모두 보존**해야 한다.
- **P02 (완료 스케줄링):** wake 원인과 실제 진전 판정은 기존 `completion_phase_diagnostics`의 `loop`/`permit`/`backoff` 카운터를 쓰고, 이 sink는 접수 경로만 다룬다. 두 sink를 합치지 않는다.
- **P03 (자원 분리):** 세션 소유자 목록은 `db_sessions` label이다(`resolve_context`, `admit_turn`, `bind_run_lookup`, `bind_run_commit`, `prepare_dispatch`, `record_accepted`). foreground 세션과 background 워커 세션의 예산을 나눌 때 이 label로 구분한다.
- **P04 (Chat 잠금):** 위의 미확정 상태와 `lock_probe`/`observe_blocked_session` 도구. blocker 증거 형식은 이미 고정됐다.

## 남은 위험

- `provider_run` 종료는 `_events`의 `finally`에서 닫는다. 이 생성기가 소비되지 않고 GC될 때 종료 레코드는 생성기 종료 시점에 남으므로, 그 구간은 provider 실행 시간보다 길게 보일 수 있다. 집계기는 이를 감지하지 못하므로 P05 해석 때 `provider.completed`의 `latencyMs`와 교차 확인해야 한다.
- API의 pool 대기 측정은 `db_session`으로 감싼 접수 경로 세션에만 있다. 워커 세션의 pool 대기는 아직 측정되지 않으며, P03이 foreground/background 예산을 나눌 때 필요하면 같은 wrapper를 확장하면 된다.
- 링 버퍼 20,000칸은 100 동시 종료 시나리오에는 넉넉하지만 1000 규모 장시간 실행에서는 넘칠 수 있다. 넘치면 drop이 보고되고 무결성 게이트가 실패하므로 조용한 손실은 없다. P05에서 drop이 나오면 버퍼를 키우거나 중간 drain을 넣고 다시 측정해야 한다.
- 계측 자체가 요청 경로에 비용을 더한다(구간당 dict 2개와 deque append). P05 비교는 계측이 켜진 상태끼리 해야 공정하다.

## 되돌리기

계측 commit만 되돌리면 된다. business state·스키마·마이그레이션에 의존성을 만들지 않았고 영속 계약을 바꾸지 않았다. Chat은 `src/relationship_quest_chat/operations/admission_phases.py`, `scripts/capacity/` 2개 파일, 시험 2개와 호출부 3개 파일, API는 `app/services/common/admission_phases.py`, `app/api/routes/conversation_stream.py`, `app/main.py`, 시험 1개가 전부다.

