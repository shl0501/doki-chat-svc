# 완료 처리 자원 경쟁과 검증 보완 계획

> **For agentic workers:** Use superpowers:subagent-driven-development task by task. Preserve existing failures and obtain an independent review for each implementation.

**Goal:** 완료 처리의 자원 경쟁·직렬 ACK·재시도 임대 문제를 독립적으로 해결하고, 연결 수용량과 생성·종료 처리량을 구분해 검증한다.

**Architecture:** 측정 누락부터 제거한 뒤 같은 총자원에서 한 요소씩 변경한다. 영속 결과와 정확한 claim identity가 정합성의 기준이며, 연결·알림·계측은 그 기준을 대체하지 않는다.

**Tech Stack:** Python asyncio, FastAPI, SQLAlchemy/PostgreSQL, JSONL 부하 기록, pytest.

**Spec:** 기존 `../specs/2026-09-09-concurrency-redesign.md`를 함께 읽되, 이 문서의 아래 요구사항과 기존 API/Chat 구현 계획을 실제 변경 기준으로 사용한다. 근거는 `../../concurrency/cleanup-timestamp-addendum.md`, `../reports/receipt-slot-pair-2026-09-10/README.md`다.

## 범위와 불변 조건

- 이번 요청에서 즉시 실행하는 범위는 이 계획 작성 후 **T1 계측과 T2 부하 테스트 보완**이다. T3–T7은 이후 제품 변경 및 용량 검증 계획이며, 계획 수립만으로 완료 표시하지 않는다.
- API 기준 소스는 `e1c483b4441b40ffc0d536e9fa3edea8cdba1ac2`, Chat 작업 시작 기준은 `6a4f03e2`다. 원본 프로젝트와 기존 실패 산출물은 보존한다.
- 생성 결과·통화 종료의 성공 조건, 전체 대화 문맥, exact token/digest fencing, lease 만료 규칙을 완화하지 않는다.
- 기존 normal1000은 논리 통화1,000개/활성 actor300개/15회 scheduled action per second/300초의 mixed workload다. 이를1,000동시 SSE나15 message/s로 표시하지 않는다.
- 기존1,200초 driver 제한과 cleanup concurrency4를 먼저 유지한다. timeout 뒤 진단 보고서를 만들더라도 원래 FAIL을 PASS로 바꾸지 않는다.
- 역할 분리 시 DB 연결·스레드·HTTP 연결·실행 슬롯·대기 수·버퍼 바이트 총량과 surge 합계를 모두 명시한다. 별도 pool을 같은 크기로 추가하는 방식은 고정 총량 비교가 아니다.
- 계측 라벨은 고정된 phase/outcome뿐이다. 사용자·run·event ID, 예외 메시지, 본문, 토큰은 운영 지표 라벨에 넣지 않는다. 최근 이벤트는 유한 ring으로 제한한다.
- fixture의 비공개 기록에는 재현에 필요한 synthetic request identity만 저장한다. token/header/dialogue 전체는 기록하지 않는다. 운영 raw SQL/개인 데이터 수집을 추가하지 않는다.
- 테스트는 작게 먼저 실행한다. 전체 부하, 실제 PG, 장애 시험은 서로 겹치지 않게 실행한다. push·배포·실제 음성 제공자 요청은 이 작업에 포함하지 않는다.

## 선택한 접근

단순히 슬롯·poll 빈도·timeout을 늘리는 접근은 배제한다. 우선 bounded 계측과 timeout에도 남는 시험 기록을 만든다. 그 근거로 자원 배분과 ACK 실행을 분리하고, 재시도 오류는 별도 변경으로 검증한다. 새 메시지 broker를 도입하는 전면 재작성은 현재 근거에 비해 범위가 크므로 이 계획에 포함하지 않는다.

## T1: 완료 consumer의 접수 전 실패부터 계측한다 — 이번 실행

**Files (API repository):**
- Create: `app/services/conversation/completion_phase_diagnostics.py`.
- Modify: `app/services/conversation/finalization_lifecycle.py`, `app/api/routes/internal_capacity.py`.
- Test: `tests/test_completion_phase_diagnostics.py`, 기존 completion/capacity endpoint 관련 테스트.

**Interface:** 프로세스별 fixed-label snapshot을 기존 보호된 capacity 응답의 `completion_phases`에 추가한다. 기존 completion event 필드는 유지한다. phase는 permit/ack_batch/pending_lookup/remote_claim/local_claim/closed_reconciliation/readiness/apply/retry/release/backoff/loop로 고정하고 outcome은 requested/acquired/completed/rejected/error/timeout/cancelled로 제한한다. 최근 scalar 이벤트64개와 고정 counter 집합만 유지하며 숫자 누적은 유한 범위로 포화시킨다. 소요 시간은 monotonic 기준이다.

- [x] 접수 전에 CapacityExceeded가 발생해도 loop/permit rejected가 남는 red test를 작성한다.
- [x] ACK HTTP 실패, claim 실패, apply timeout, cancellation을 각각 주입해 정확한 phase/outcome을 확인한다. 취소를 삼키거나 exception identity를 바꾸지 않는다.
- [x] 기존 실행 순서와 permit 보유 범위를 바꾸지 않고 observer context를 추가한다. 실패 전에 event를 받지 못해도 기록한다.
- [x] acquired wait와 permit 보유 시간, phase duration을 구분한다. 중첩 시간의 합을 wall time으로 표시하지 않는다. backoff는 예정 시간과 실제 경과 시간을 구분한다.
- [x] collector의 label cardinality와 ring 상한을 검사하고 `/internal/capacity` 인증·응답 경로에서 snapshot을 확인한다.
- [x] focused pytest 및 독립 리뷰 후 commit한다. 정상 response·lease·retry scheduling이 변하지 않은 것을 검토한다.

```python
# Required behavioral assertion, using an injected failing permit:
assert snapshot['counters']['permit.rejected']['events'] == 1
assert claimed_events == 0
assert original_exception_was_propagated_or_handled_by_existing_path
```

**완료 기준:** 이전에 로그에만 남던 pre-claim 실패가 phase 지표에 남고, 고정 label·메모리 상한과 기존 취소/예외 의미가 유지된다. 이 단계의 지표는 aggregate이며 정확한 cross-process commit timing으로 설명하지 않는다.

## T2: 부하 테스트의 목적과 timeout 기록을 바로잡는다 — 이번 실행

**Files (Chat repository):**
- Modify: `scripts/capacity/measure.py`, `scripts/capacity/driver.py`, `scripts/capacity/runtime.py`.
- Create: `scripts/capacity/progress_ledger.py` 또는 동일 책임의 작은 모듈.
- Test: `tests/capacity/test_progress_ledger.py` 및 실제 driver/runtime 통합 focused 테스트.

**Interface:** 비공개 `progress.jsonl`에 순번·monotonic time·phase와 `arrival`, `request_start`, `request_finish`, `phase`, `stream_open`, `stream_close`를 append/flush한다. 순번과 request ID는 fixture 내부 값이다. reducer는 saved files만 읽어 `partial-summary.json`을 생성한다.

- [x] started-without-finish, busy arrival, end/opening retry arrival, 손상된 마지막 줄을 입력하는 reducer red test를 작성한다.
- [x] scheduled action과 실제 message POST를 구분한다. 기록된 started/busy와 아직 발행되지 않은 scheduled opportunity를 같은 수로 취급하지 않는다.
- [x] request 시작을 await 전에 기록하고 종료·취소를 구분한다. ledger에서 완료를 확인하지 못한 request는 right-censored로 표시하며 실제 서버 실패로 단정하지 않는다.
- [x] client HTTP stream live/peak와 논리 통화 수·actor 수를 별도 필드로 보고한다. client count를 server SSE established count로 표시하지 않는다. 취소 시 counter가 해제되는 것을 검사한다.
- [x] init/paced/drain/cleanup/audit phase 경계를 기록하고 시간 초과 시 어느 phase였는지 복원한다. 현재 phase가 task 시작 phase를 덮어쓰지 않게 한다.
- [x] launcher timeout/driver error에도 기존 종료·archive·cleanup 동작을 유지하며 reducer를 호출한다. partial 보고서에 aggregate FAIL/INCOMPLETE와 없는 증거를 명시한다.
- [x] workload/cleanup/audit 판정을 구분한다. 필요한 audit가 없으면 overall PASS가 불가능해야 한다. 기존 gate를 완화하지 않는다.
- [x] normal1000을 `mixed_lifecycle`로 명시하고 설정된 call/actor/action rate와 관측된 request/stream 수를 함께 기록한다.
- [x] 단위 테스트와 실제 driver wiring 테스트를 실행하고 독립 리뷰 후 commit한다. per-token logging이나 매행 fsync를 추가하지 않는다.

```python
# Required reducer behavior for an interrupted run:
assert partial['overall_verdict'] != 'PASS'
assert partial['requests']['right_censored'] == 1
assert partial['schedule']['busy'] == 1
assert partial['audit_verdict'] == 'INCOMPLETE'
```

**완료 기준:** timeout으로 마지막 report가 없어져도 도구가 실제로 발행한 작업과 기록되지 않은 완료를 구분할 수 있고, 1,000 logical calls가1,000 SSE로 오인되지 않는다. 마지막 줄 손상은 명시하며 중간 기록 손상을 정상 자료처럼 처리하지 않는다.

## T3: 같은 총량에서 실행 자원을 역할별로 배분한다 — 제품 변경 계획

**Files:** API `services/common/capacity.py`, `conversation/finalization_worker.py`, fleet manifest/settings; Chat `adapters/http/app.py`, bounded call runner/settings/fleet 검증.

**순서:** API normal/completion/receipt/recovery 배분과 Chat receipt/lifecycle/renewal 배분을 서로 다른 실험으로 나눈다. 총4슬롯의 분배는 T1에서 측정한 hold/wait와 지속 유입을 기준으로 정하고 manifest에 명시한다. 숫자를 미리 운영 권장값으로 확정하지 않는다.

- [ ] 같은 actor가 반복 재접수해 다른 역할이 진행하지 못하는 상황을 deterministic saturation test로 고정한다.
- [ ] 역할별 최소 진행 보장과 bounded global queue를 설계한다. 비어 있는 예약 자원을 빌릴 경우 회수 의미를 명시하고, 실행 중인 작업을 강제로 취소해 회수하지 않는다.
- [ ] API downstream HTTP/DB와 Chat runner/DB까지 allocation 합계를 검사한다. API permit만 분리하고 완료라고 표시하지 않는다.
- [ ] slow downstream, 신규 접수 폭주, ACK backlog, lease renewal 동시 상황에서 필요한 역할이 진행하는지 검사한다.
- [ ] 동일 총량 대조 시험으로 일반 처리량 손실과 종료 지연을 함께 판정한다.

**완료 기준:** 특정 consumer에게 슬롯을 주는 데 그치지 않고, 고정 총량에서 필요한 역할의 진행과 대기 상한이 검증된다. 공유 정책 row lock은 원인 증거 없이 제거하지 않는다.

## T4: ACK가 새 결과 수신을 직렬로 막지 않게 한다 — 제품 변경 계획

**Files:** API `conversation/run_event_consumer.py`, 필요한 경우 `run_event_ack_worker.py`, protected metrics/tests.

- [ ] 느린 ACK 한 건이 들어와도 새 결과 apply가 진행해야 하는 red test를 작성한다.
- [ ] 영속 ack_pending을 기준으로 고정 개수 ACK worker를 두고, claim/apply와 ACK의 실행 예산을 분리하되 T3 총량 안에서 배분한다. 이벤트별 unbounded task를 만들지 않는다.
- [ ] exact token/digest/version 조건, 늦은 old-token ACK, source ACK 성공 후 local commit 실패를 검사한다.
- [ ] ACK 지연으로 늘어나는 source reservation과 redelivery를 측정하고 backlog age/count 상한·접수 역압을 유지한다.
- [ ] 최대 claim batch와 byte 상한을 유지한다. lease 시간이 부족한 batch를 무작정 늘리지 않는다.
- [ ] before/after 시험에서 claim/apply 지연, ACK backlog, API/Chat pool 대기를 함께 비교한다.

**완료 기준:** ACK가 느려도 새 결과 반영은 정해진 예산 안에서 진행하고, 미확인 결과·source credit을 무한히 누적하지 않는다.

## T5: 복구 가능한 완료 반영 오류의 원격 임대를 정확히 반환한다 — 제품 변경 계획

**Files:** API `conversation/finalization_lifecycle.py`, `tests/test_completion_retry_release.py`; Chat 실제 PG 계약 테스트.

- [ ] `LIFECYCLE_APPLY_FAILED`의 durable local retry 후에도 remote claim이 남는 현재 동작을 red test로 재현한다.
- [ ] local retry commit을 확인한 뒤 operation/digest/token과 local attempt를 다시 검사한다. 미반영·lease 미소유 상태가 일치할 때만 exact release를 호출한다.
- [ ] 성공 commit 여부가 불명확하거나 경쟁 applier가 존재하면 조기 반환하지 않는다. `claim is None` 전체에 release를 추가하지 않는다.
- [ ] release 전후 process kill, release 응답 유실, 이미 applied, 새 claim token, lease lost를 검증한다.
- [ ] 실제 PG+HTTP fault에서 오류 뒤120초 전체 lease를 불필요하게 기다리지 않고 복구되는지 확인한다. crash fallback lease 자체는 줄이지 않는다.

**완료 기준:** 안전하게 반환 가능한 오류에서만 빠른 재시도가 가능하며, unknown commit과 중복 적용 방지 규칙은 유지된다.

## T6: 목적별 부하 시험을 분리한다 — T2 기반 후속 용량 검증 계획

- [ ] 연결 수용 시험은 목표1,000개를 실제로 동시에 연 상태에서 유지한다. client connection pool/FD 제한과 server별 active SSE를 함께 기록한다. ready barrier 뒤 유지 구간을 측정한다.
- [ ] 생성 처리량 시험은 message arrival를 lifecycle retry로 대체하지 않는다. 보내지 못한 arrival·거절·실행 완료를 각각 기록한다.
- [ ] 종료 처리량 시험은 이미 준비된 통화 집합에 독립적인 end arrival를 주고, 첫 요청과 재시도 포함 완료 시간을 모두 측정한다.
- [ ] 혼합 시험은 기존 normal1000을 보존하고 세 경로의 결합 효과를 별도로 확인한다. cleanup 동시성 변경은 새 profile로 기록한다.
- [ ] API/Chat1·2·4프로세스 비교에서 선택한 모든 총자원과 host 자원을 명시한다. 같은 호스트의 결과를 multi-host/WebRTC/provider 용량으로 해석하지 않는다.

**완료 기준:** 연결 수·message 처리량·종료 처리량·혼합 실패를 각각 설명할 수 있다. 기존 FAIL은 새 시험 PASS로 덮어쓰지 않는다.

## T7: 단계별 통합 판정과 보고

- [ ] T1/T2의 source SHA, focused 테스트, 독립 리뷰 결과를 기록한다.
- [ ] 제품 변경 T3/T4/T5는 개별 commit과 개별 검증으로 관리한다. 여러 변경을 한꺼번에 켠 결과만으로 원인을 주장하지 않는다.
- [ ] missing/timeout/censored 자료를 제외한 성공 요청만으로 지연 개선을 계산하지 않는다.
- [ ] 각 보고서는 구현 완료·재현 성공·용량 미달·미검증을 구분한다. 모든 요구 gate가 충족되기 전1,000통화 지원을 선언하지 않는다.

## 실행 근거

- T1은 API `122261b`에 통합했다(원본 구현 `2420347`). 구현자와 독립 리뷰어의 focused60개 시험이 통과했고, root도 동일60개를3.64초에 확인했다. 기존 SQLite FK-drop 경고35개는 유지됐다. LLMWiki 검증과 skill 동기화 검사는 통과했으며 기존 문서 최신성 경고3개가 남았다. 프로세스별 고정 counter·최근64개 기록·포화 표시를 추가했고, 자원 배분·실행 순서·lease·release는 변경하지 않았다.
- T2는 Chat `12ec6aeb`와 `dce9baa7`에 통합했다(원본 `2625c20d`, `fa64614d`). 최종 root 관련97개 시험이30.56초에 통과했고, 독립 리뷰의 ledger/measure15개 시험도 통과했다. 기록 손상·취소를 성공으로 처리하던 두 판정 문제와 다른 fixture에 새 gate가 잘못 적용될 가능성을 보완했다.
- T3–T5 제품 변경은 Chat `276f4723` / API `79e544f` 격리 분기에 있다. 같은 총량 역할 바닥값은 기본 OFF다. ACK 워커 분리와 APPLY_FAILED 원격 반환은 기본 경로다. T6 분리 부하와 1,000명 혼합 재시험은 실행하지 않았고 기존 FAIL을 유지한다. 상세는 `../reports/2026-09-10-completion-contention-t3-t7.md`.
