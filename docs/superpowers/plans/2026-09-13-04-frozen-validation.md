# R04 Frozen Validation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 새 baseline과 개선본을 같은 하네스로 비교해 메시지와 종료 목표를 별도로 판정한다.

**Architecture:** 필수 구현과 하네스를 먼저 동결한다. 원시 결과와 workload 구성을 보존하고 누락된 비교를 완료로 처리하지 않는다.

**Tech Stack:** Python 3.12, FastAPI, asyncio, SQLAlchemy, PostgreSQL, pytest.

**Spec:** [선행 구조 검토와 목표 설계](/Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat/docs/superpowers/specs/2026-09-13-ready-work-execution-design.md)

## Global Constraints

- Python 3.12와 각 저장소의 잠금 파일·전용 가상환경을 사용한다.
- API 1개, Chat 1개, assessment 프로세스 7개, 기존 pool·thread·HTTP·provider 상한과 DB 총예산 80을 유지한다. 요청 소유권 100을 늘리지 않는다.
- `/end`의 정산 결과 응답과 45초 계약을 유지하며 end100 p95 목표는 3초이다. ACK 완료는 응답의 새 선행 조건으로 만들지 않는다.
- P01 접수·P02 inbox/claim/fencing의 정확성 개선과 원래 정산·cursor·idempotency 계약을 보존한다.
- 네트워크·관측 대기는 DB 점유와 구분한다. 취소가 와도 실제 close/invalidate가 끝나기 전에는 점유 몫을 돌려주지 않는다.
- 이번 요청은 계획 작성이다. 이후 실행자는 R00–R03의 구현·정확성 검토를 모두 끝내고 R04에서만 성능 부하를 실행한다. 작은 결정적 재현과 기존 자료의 오프라인 분석은 앞 단계에서 허용한다.
- 기존 FAIL 증거와 무관한 dirty 파일을 보존한다. 자기 파일만 커밋하고 push·배포는 하지 않는다.

---

## 파일과 입력

- [scripts/capacity/completion_measurement_run.py](/Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat/scripts/capacity/completion_measurement_run.py)를 수정 대상으로 삼는다.
- [scripts/capacity/completion_measurement_report.py](/Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat/scripts/capacity/completion_measurement_report.py)를 수정 대상으로 삼는다.
- [scripts/capacity/driver.py](/Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat/scripts/capacity/driver.py)를 수정 대상으로 삼는다.
- [tests/capacity/test_completion_measurement.py](/Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat/tests/capacity/test_completion_measurement.py)를 수정 대상으로 삼는다.

입력은 R00–R03의 인계, 현재 기준 Chat `290c2c82`/API `7a116ab`, 최종 구현 두 SHA이다. 결과는 `/Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat/docs/reports/2026-09-13-ready-work-results.md`와 같은 이름의 JSON에 남긴다.

## Task 1: 실행 가능한 clean A/B를 준비한다

**Interfaces:** 측정기가 명시적 Chat/API source 경로와 expected SHA, instrumentation SHA, profile hash를 기록해야 한다. 현재 고정 EXPECTED_CHAT guard는 삭제하지 않고 명시한 경로 검증으로 확장한다.

- [ ] baseline 두 SHA를 별도 `codex/` worktree로 복원한다. 같은 잠금 파일과 전용 `.venv`를 사용하고 실제 import 경로를 검사한다. baseline business 코드는 변경하지 않는다.
- [ ] 공통 관측 patch만 baseline에 적용할 경우 diff/hash를 보존하고 두 쪽에 같은 계측을 적용한다. baseline과 개선본 모두 같은 하네스를 사용한다.
- [ ] manifest 비교에서 API/Chat/worker 수, thread/pool/HTTP/provider 상한, request owner, fake 지연, policy shadow/enforce, workload가 같지 않으면 실행 전에 실패시킨다.
- [ ] 실제 설정에서 API B=4와 Chat lifecycle concurrency를 읽어 기록한다. 소스 기본값을 runtime 값으로 대신하지 않는다.
- [ ] 순차 실행용 명령 목록과 네 개의 고유 출력 경로를 인계에 적고 `--check` 및 하네스 시험을 끝낸다. baseline 명령도 반드시 포함한다.

## Task 2: 필수 네 실행과 정합성 확인

- [ ] 모든 구현·검토 뒤 baseline end100, revised end100, baseline normal1000, revised normal1000을 순차 실행한다. 다른 부하와 겹치지 않는다.
- [ ] end100은 100개 동시 종료이며 normal1000은 1,000명 등록/300명 활성/15 actions per second/300초다. 같은 설정에서도 adaptive workload의 구성은 달라질 수 있으므로 예정·시작·busy·완료와 종류별 수를 모두 보고한다.
- [ ] 각 요청별 종료 전 구간과 실제 execution service time을 계산한다. p95끼리 빼지 않으며 동시 실행 수는 active stage의 겹침으로 직접 계산한다.
- [ ] resource owner의 phase별 체류와 거절을 초기화·paced·cleanup으로 나눈다. 대표 표본의 0.13–0.22초를 전체 server-added 지연으로 일반화하지 않는다.
- [ ] 성공/실패/미완료 latency를 별도로 보고한다. ACK는 충분한 drain 뒤 재수집하고 18건 누락을 0ms나 성공으로 처리하지 않는다. 응답 SLA와 ACK 수렴은 별도 gate다.

## Task 3: 목표와 완료를 분리한다

| 영역 | 필수 판정 |
|---|---|
| end100 | 100건 응답·실패 0·p95≤3초와 기존 정확성 gate를 적용한다. |
| mixed | 용량/lock 등 예상 밖 오류 0, 미완료 0, 기존 server-added/downstream/assessment gate를 적용한다. busy 미시작은 별도로 표시하며 성공률 분모에서 숨기지 않는다. |
| correctness | history/run/settlement/ACK 재시도·lease 감사와 cleanup을 통과해야 한다. |
| comparison | baseline과 revised 모두 완료되고 같은 환경·관측·구성을 비교할 수 있어야 한다. |

- [ ] latency FAIL이어도 결과 보고서를 완성할 수 있다. 그러나 baseline이나 필수 단계 자료가 빠지면 comparison=INCOMPLETE이며 R04 전체 완료로 표시하지 않는다.
- [ ] 결과가 목표를 놓치면 가장 큰 실제 대기·실행 단계와 수정 효과를 보고한다. 코드 수정이 필요하면 기존 실패 자료를 보존하고 구현·정확성 검토·동결을 다시 끝낸 뒤 재측정한다.
- [ ] 1,000 동시 SSE, 배포 CPU/메모리 제한, 백만 행 계획은 이번 필수 시험에서 검증하지 않았다고 쓴다. 한 서버의 모든 용량을 검증했다는 표현을 쓰지 않는다.
- [ ] 원시 dump/DSN/로그는 비공개로 남기고 검토한 집계만 커밋한다. 실행이 소유한 process/DB만 정리한다.

## 명령 계약

현재 하네스의 `--scenario end100|normal1000`, `--api-source`, `--output`, `--check`, `--execute`를 유지한다. R04에서 source guard를 확장한 뒤 baseline/revised 각각의 Chat 작업 디렉터리에서 실행한다. 실행자가 채워야 하는 SHA·출력 경로는 Task 1에서 검증 후 확정하는 런타임 입력이며 임의의 baseline 대체는 허용하지 않는다.

```bash
cd /Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat
.venv/bin/python -m pytest tests/capacity/test_completion_measurement.py tests/capacity/test_command_stage_report.py -q
.venv/bin/python -m scripts.capacity.completion_measurement_run --scenario end100 --check
.venv/bin/python -m scripts.capacity.completion_measurement_run --scenario normal1000 --check
```

**완료 조건:** 필수 A/B와 gate 판정, 요청별 단계 coverage, 실패·미시작·누락 집계가 모두 있어야 한다. **rollback:** 자료를 삭제하지 않으며 구현 rollback은 R01–R03의 commit 경계에 따른다. 배포는 수행하지 않는다.
