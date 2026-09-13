# P05 Final Validation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 모든 구현을 마친 뒤 동일 자원과 명시한 작업량으로 개선 여부를 판정한다.

**Architecture:** 기존 하네스와 보존한 workload를 사용하되 과거 결과와 새 clean A/B를 구분한다. 측정기는 소스와 환경을 동결하고 실패·누락·미완료를 함께 보고한다.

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

## 선행 조건과 파일

P00–P04 인계와 correctness 검토가 완료돼야 한다. P04가 무수정이면 원인 미확정 상태를 측정 보고서에 그대로 포함한다. 이 문서의 하네스 수정도 완료한 뒤 부하를 시작한다.

- `/Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat/scripts/capacity/completion_measurement_run.py`를 대상으로 한다.
- `/Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat/scripts/capacity/completion_measurement_report.py`를 대상으로 한다.
- `/Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat/scripts/capacity/driver.py`를 대상으로 한다.
- `/Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat/scripts/capacity/resource_limits.py`를 대상으로 한다.
- `/Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat/tests/capacity/test_completion_measurement.py`를 대상으로 한다.

최종 보고서는 `docs/reports/2026-09-12-single-host-execution-results.md`와 같은 이름의 JSON에 만든다. 원시 자료는 고유한 `/private/tmp/rqc-capacity-final-*` 디렉터리에 보존한다.

## Task 1: 실행 환경과 평가 기준을 동결한다

- [ ] 두 저장소의 구현·관련 회귀 시험을 완료하고 SHA·dirty diff·migration·환경 잠금 파일을 기록한다. API wiki 검증과 agent skill sync도 완료한다.
- [ ] 새 baseline은 공통 설계의 시작 SHA를 별도 worktree로 복원한다. 개선본과 같은 하네스·instrumentation을 사용하되 baseline business 코드는 바꾸지 않는다. 소스 import 경로와 editable install을 검증한다.
- [ ] 기존 측정기의 고정 `EXPECTED_CHAT` 및 controller/source identity guard를 읽는다. 별도 worktree 실행이 필요하면 명시적인 source 경로와 expected SHA 검증으로 바꾸고 잘못된 checkout 차단 시험을 추가한다. 검증을 제거하지 않는다.
- [ ] API 1, Chat 1, assessment 7, generation 16, API DB 5+10, Chat DB 6+2, worker 각각 6+0, 전체 연결 예산 80을 동일하게 유지한다. P03의 11/4는 기존 15 안의 분할임을 기록한다.
- [ ] 1,000 users/300 active/15 actions per second/300초, fake dialog 0.5초·assessment 1초·clip 0.1초 조건을 동결한다. 100개 동시 종료도 별도로 수행한다.
- [ ] 호스트 CPU·메모리와 프로세스 배치를 기록한다. 기존 macOS 시험은 host process이며 PG만 Docker였으므로 “특정 CPU/메모리 제한의 서버가 검증됐다”고 표현하지 않는다. 배포 자원에 대한 주장은 실제 제한 아래 별도 실행한 경우에만 한다.

## Task 2: 하네스와 보고서를 먼저 검증한다

**Interfaces:** 보고서에는 `functional_passed`, `latency_passed`, `measurement_integrity_passed`, 요청/성공/실패/미완료 수, 단계별 p50/p95/p99, sample coverage, 자원 상한, 두 SHA, workload hash를 포함한다. 이미 존재하는 필드는 재사용한다.

- [ ] 기존 workload가 종료 결과에 따라 다음 요청을 달리하는 점을 보존해서 보고한다. 비교 보고서에 scheduled/started/busy-skipped/completed를 모두 추가하고 구성 차이를 표시한다.
- [ ] 같은 입력 schedule을 비교할 보조 시험이 필요하면 schedule을 사전 생성·동결하고 두 소스에 재사용한다. 실패 뒤 불가능한 turn을 다른 성공 요청으로 대체하지 않는다. 이 보조 시험은 기존 mixed workload를 대체하지 않는다.
- [ ] 성공 요청의 p95만으로 통과하지 않게 실패율 gate를 작성한다. 누락 시각, telemetry drop, unresolved identity, 불완전 cleanup은 0이나 성공으로 처리하지 않는다.
- [ ] 기존 `driver.py`의 server-added p95 250ms 및 downstream p95 1,000ms 등 workload별 적용 gate를 표로 추출하고 시험으로 고정한다. baseline도 실패하면 목표를 완화하지 않고 함께 FAIL로 보고한다.
- [ ] 기존 측정기 두 시나리오의 `--check`와 하네스 단위 시험을 통과시킨다. 실행 명령과 출력 경로·순서를 인계 문서에 미리 기록한다.

```bash
cd /Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat
.venv/bin/python -m pytest tests/capacity/test_completion_measurement.py tests/capacity/test_admission_phase_report.py -q
.venv/bin/python -m scripts.capacity.completion_measurement_run --scenario end100 --check
.venv/bin/python -m scripts.capacity.completion_measurement_run --scenario normal1000 --check
```

## Task 3: 구현 동결 뒤 순차 측정한다

- [ ] 모든 구현·하네스 변경을 커밋한 뒤 baseline과 개선본에서 각각 end100과 normal1000을 순차 실행한다. 실행 중 소스 변경이나 다른 부하를 겹치지 않는다.
- [ ] 기존 측정 명령의 `--api-source`를 해당 쌍의 API worktree로 명시한다. `--baseline`은 비교할 저장 결과 경로로 명시하고 과거 원본을 덮어쓰지 않는다. baseline 입력 경로의 프로필만 재사용하는 것과 business source baseline을 구분한다.
- [ ] 개선본의 첫 실행 예시는 아래와 같다. 출력 경로가 이미 있으면 새 고유 suffix를 사용한다. 이 명령은 선행 조건 완료 전 실행하지 않는다.

```bash
cd /Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat
.venv/bin/python -m scripts.capacity.completion_measurement_run --scenario end100 --api-source /private/tmp/rqc-completion-progress-api-20260912 --execute --output /private/tmp/rqc-capacity-final-end100-revised-01
.venv/bin/python -m scripts.capacity.completion_measurement_run --scenario normal1000 --api-source /private/tmp/rqc-completion-progress-api-20260912 --execute --output /private/tmp/rqc-capacity-final-normal1000-revised-01
```

- [ ] 첫 A/B 결과가 서로 모순되거나 환경 간섭이 확인될 때만 양쪽을 같은 조건으로 재실행한다. 좋은 결과만 골라 보고하지 않는다. 코드 수정이 필요하면 원래 실패 자료를 보존하고 수정·정확성 검증·동결을 다시 완료한다.
- [ ] 메시지 접수→provider, provider 실행, accepted 저장, 완료 준비→정산, 정산→ACK를 분리해 보고한다. 서로 다른 집단의 p95를 빼서 단계 시간을 만들지 않는다.
- [ ] 최종 DB/history/run inventory, 미정산·미ACK 수, 영속 복구, owned process/DB cleanup을 검사한다. 원시 자료는 비공개로 보존하고 검토한 집계만 커밋한다.

## Task 4: 판정을 작성한다

| 판정 | 통과 조건 |
|---|---|
| 정확성 | 새 오류·중복 정산·누락 history가 없고 정산/ACK/audit가 수렴한다. |
| 정상 부하 | 기존 목표 workload에서 예상하지 않은 capacity/lock timeout 오류가 0이고 미완료 요청이 없다. |
| 지연 | 기존 workload별 gate와 end100 p95 3초를 모두 만족한다. |
| 측정 신뢰성 | identity/telemetry/자원/cleanup 증거가 완전하며 같은 조건을 확인할 수 있다. |

- [ ] 일부만 통과하면 항목별 결과와 전체 FAIL을 기록한다. 하네스 종료 코드 1을 실행 실패로 숨기지 않는다.
- [ ] “1,000명 등록, 300명 활성 혼합 부하” 검증과 “1,000명 동시 SSE” 검증을 구분한다. 후자는 현재 시나리오에서 검증하지 않았다고 적는다. 1,000명 동시 활성 처리량을 이 결과로 추론하지 않는다.
- [ ] P01/P02/P03/P04별 단계 변화와 남은 가장 큰 지연 구간을 설명한다. 구조 개선이 유효했는지는 결과로 판단하며 “단일 서버의 한계”라고 성급히 결론내리지 않는다.
- [ ] 최종 보고서 링크, 두 최종 SHA, PASS/FAIL, 제한을 인계한다. 배포와 모델 변경은 수행하지 않는다.

**완료 기준:** 측정과 판정이 재현 가능한 자료로 남아야 한다. 목표를 놓쳤더라도 사실대로 FAIL을 기록한 검증 작업은 완료할 수 있지만, 성능 개선 목표를 달성했다고 표시할 수는 없다.
**되돌리기:** 자료는 삭제하지 않는다. 런타임 프로세스·테스트 DB는 이 실행이 소유한 것만 정리하고, 제품 코드 rollback 여부는 결과와 해당 작업의 절차로 판단한다.
