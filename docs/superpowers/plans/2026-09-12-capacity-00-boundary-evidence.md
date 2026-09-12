# P00 Boundary Evidence Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 수초의 지연을 접수·잠금·pool·스케줄링 단계로 구분할 수 있는 증거를 만든다.

**Architecture:** 기존 correlation identity와 monotonic clock에 단계 이벤트를 추가한다. 부하 대신 소수 요청과 DB barrier로 경쟁을 재현한다.

**Tech Stack:** Python 3.12, FastAPI, SQLAlchemy, PostgreSQL, asyncio, pytest.

**Spec:** [공통 설계와 보존 계약](/Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat/docs/superpowers/specs/2026-09-12-single-host-execution-design.md)

## Global Constraints

- Python 3.12와 각 저장소의 잠금 파일을 사용한다. 공용 가상환경을 변경하지 않는다.
- API 1개, Chat 1개, assessment worker 7개와 기존 DB 연결 총예산 80을 유지한다. 프로세스·레플리카·요청 소유권 상한을 늘려 통과시키지 않는다.
- `/end`는 정산 결과를 반환하는 동기 계약과 45초 상한을 유지한다. 목표 p95는 3초 이하이다.
- 승인·중복 방지·시도 번호·lease/version fencing·정산·ACK의 영속성을 보존한다. 네트워크 대기 동안 DB 트랜잭션을 유지하지 않는다.
- 구현 중에는 단위·통합·결정적 동시성 시험만 수행한다. 모든 구현과 검토를 끝낸 뒤 P05에서만 성능 부하를 실행한다.
- 관련 없는 변경과 과거 증거를 보존한다. 자기 파일만 stage하며 push·배포는 포함하지 않는다.

---

## 입력과 변경 파일

입력은 공통 설계의 시작 SHA와 추가 집계이다. 현재 관측으로 API와 Chat 중 어느 쪽이 수초를 독점했는지 단정하지 않는다.

- `/private/tmp/rqc-completion-progress-api-20260912/app/api/routes/conversation_stream.py`를 대상으로 한다.
- `/private/tmp/rqc-completion-progress-api-20260912/app/services/conversation/finalization_worker.py`를 대상으로 한다.
- `/private/tmp/rqc-completion-progress-api-20260912/app/services/common/capacity_metrics.py`를 대상으로 한다.
- `/Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat/src/relationship_quest_chat/adapters/storage/postgres/repository.py`를 대상으로 한다.
- `/Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat/scripts/capacity/db_timing.py`를 대상으로 한다.
- `/Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat/scripts/capacity/completion_measurement_report.py`를 대상으로 한다.

신규 시험은 API `tests/test_admission_phase_diagnostics.py`, Chat `tests/capacity/test_admission_phase_report.py`에 만든다. 공통 수집기를 새로 만들기 전에 기존 계측 sink를 재사용할 수 있는지 확인한다.

## Task 1: 단계 이벤트 계약을 고정한다

**Interfaces:** 기존 turn id, generation job id, attempt를 소비한다. 다음 JSON 레코드를 생산한다. `phase`는 아래 enum만 사용하고, `started_ns`·`ended_ns`는 같은 프로세스 monotonic 값이다.

```json
{"schema_version":1,"event":"admission_phase","role":"api","phase":"admission_tx","correlation_id":"fixture-turn","attempt":1,"started_ns":100,"ended_ns":200,"outcome":"ok"}
```

- [ ] API 단계는 `context`, `admission_tx`, `upstream_headers`, `accepted_commit`으로 정의한다. Chat 단계는 `admission_tx`, `provider_wait`, `provider_run`으로 정의한다. 중첩 구간을 합산하지 않도록 부모·자식 관계를 보고서에 적는다.
- [ ] turn id 생성 전에는 기존 request correlation을 사용하고, 생성 뒤 request→turn→job/attempt 연결 레코드를 남긴다. 없는 id를 만들어 매칭하지 않는다.
- [ ] 성공·예외·취소 모두 종료 레코드를 한 번 남기는 시험을 작성한다. 중복·누락·음수 구간·attempt 불일치는 집계 오류로 보고한다.
- [ ] 기존 sink가 동기 파일 쓰기를 수행하면 요청 경로에 추가 동기 flush를 넣지 않는다. 유한 버퍼와 drop count를 사용하고 drop이 있으면 계측 무결성은 실패로 판정한다. buffer 수명과 종료 drain은 테스트한다.

## Task 2: 잠금과 연결 점유를 구분한다

**Interfaces:** 단계 보고서는 `duration_ms`, `sample_count`, `missing_count`, `invalid_count`를 제공한다. pool 획득 대기와 checkout→checkin 점유 시간은 별도 지표로 제공한다.

- [ ] API DB 트랜잭션 시작·commit·rollback·checkin을 연결해 점유 시간을 기록한다. 네트워크 구간을 DB 단계로 포함하지 않는다.
- [ ] Chat의 `start_generation_attempt`와 capacity SQL 호출에 구간을 붙인다. 관측용 DB 연결은 애플리케이션 pool을 사용하지 않으며 연결 총예산에 포함한다.
- [ ] 실제 PG에서 서로 다른 run 두 개와 같은 run 두 개를 각각 barrier로 제어한다. `pg_blocking_pids`, wait event, relation/advisory key, blocker transaction age를 기록한다. SQL 파라미터와 사용자 내용을 기록하지 않는다.
- [ ] baseline에서 지연된 구간과 아직 재현하지 못한 구간을 구분한다. 특정 전역 잠금 가설이 재현되지 않으면 P04에 미확정 상태로 넘긴다.

## Task 3: 오프라인 집계 계약을 검증한다

- [ ] fixture에는 10ms/30ms 두 구간, 누락 종료 1건, 다른 attempt 1건을 넣는다. nearest-rank p95는 30ms이고 유효 표본은 2개여야 한다. 누락 표본을 0ms로 넣지 않는다.
- [ ] cross-process 구간은 기존 하네스가 검증한 동일 호스트 시간축만 사용한다. 그렇지 않은 자료는 프로세스별 시간으로 분리한다.
- [ ] P01에 접수 세션 목록과 lock 순서를, P02에 wake 원인과 실제 진행 판정을, P03에 세션 소유자 목록을, P04에 blocker 증거를 인계한다.

**완료 기준:** 합성 자료의 계산과 취소 경계가 검증되고 작은 동시성 시험이 재현 가능해야 한다. 부하 수치가 없어도 P00은 완료할 수 있다.
**되돌리기:** 계측 commit만 되돌린다. business state나 스키마에 의존성을 만들지 않는다.

## 검증과 인계

```bash
cd /private/tmp/rqc-completion-progress-api-20260912
.venv/bin/python -m pytest tests/test_admission_phase_diagnostics.py tests/test_completion_phase_diagnostics.py -q
.venv/bin/python scripts/llmwiki validate
scripts/sync-agent-skills --check
```

- [ ] 신규 회귀 시험은 수정 전 실패, 수정 후 통과한 결과를 기록한다. 시간 지연만으로 경쟁을 만들지 않고 barrier/event 또는 실제 DB 잠금을 사용한다.
- [ ] 실제 PostgreSQL이 필요한 시험은 skip을 통과로 세지 않는다. 공통 설계의 시험 환경 절차를 따른다.
- [ ] 이 작업이 만진 파일만 커밋하고, 결과를 `docs/reports/2026-09-12-capacity-P00-handoff.md`에 남긴다. API 작업의 인계 문서도 Chat 저장소에 쓴다.
- [ ] 보고서에는 두 저장소 SHA, 변경한 인터페이스, 검증 명령과 실제 결과, 남은 위험, 후속 작업의 전제, 되돌릴 커밋을 적는다. 성능 개선 수치는 P05 전까지 쓰지 않는다.

**실행 요청문:** 공통 설계와 총괄 계획을 읽고 P00를 수행하라. 선행 산출물을 확인하고 이 문서의 범위만 구현하라. 기존 코드와 계획이 다르면 증거와 수정한 결정을 인계 문서에 남겨라. 승인된 보존 계약을 약화하지 말고, 시험과 자기 검토를 끝낸 뒤 작업 파일만 커밋하라. 부하 시험은 P05 전까지 실행하지 마라.

Chat 검증은 아래 명령으로 별도 실행한다.

```bash
cd /Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat
.venv/bin/python -m pytest tests/capacity/test_admission_phase_report.py tests/capacity/test_completion_measurement.py -q
```
