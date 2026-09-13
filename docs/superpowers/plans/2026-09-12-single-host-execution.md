# Single Host Execution Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 세 가지 구조 개선과 Chat 잠금 검증을 독립적으로 실행하고 마지막에 동일 조건으로 측정한다.

**Architecture:** P00에서 측정 경계를 확정하고 P01–P04를 구현한다. 공유 파일의 동시 수정을 피한 뒤 P05에서 두 저장소를 동결한다.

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

## 문서와 실행 순서

| 순서 | 실행 문서 | 선행 조건 | 산출물 |
|---|---|---|---|
| P00 | [경계 계측과 결정적 재현](/Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat/docs/superpowers/plans/2026-09-12-capacity-00-boundary-evidence.md) | 공통 설계를 읽는다. | 단계 계약·재현 시험·계측을 만든다. |
| P01 | [정상 메시지 접수 통합](/Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat/docs/superpowers/plans/2026-09-12-capacity-01-message-admission.md) | P00 인계를 확인한다. | 이미 연결된 call의 신규 메시지를 한 접수 트랜잭션으로 처리한다. |
| P02 | [완료 진행과 복구 분리](/Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat/docs/superpowers/plans/2026-09-12-capacity-02-completion-scheduling.md) | P00, P01 인계를 확인한다. | 중복 claim과 불필요한 wake를 줄인다. |
| P03 | [foreground/background 자원 분리](/Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat/docs/superpowers/plans/2026-09-12-capacity-03-resource-isolation.md) | P01, P02를 완료한다. | DB 점유와 HTTP 대기의 예산을 분리한다. |
| P04 | [Chat 잠금 구간 검증 및 축소](/Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat/docs/superpowers/plans/2026-09-12-capacity-04-chat-lock-scope.md) | P00을 완료한다. | 잠금 재현과 근거가 있는 수정 또는 무수정 판정을 남긴다. |
| P05 | [최종 단일 호스트 검증](/Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat/docs/superpowers/plans/2026-09-12-capacity-05-final-validation.md) | P00–P04 검토를 모두 완료한다. | 변경 전후 결과와 PASS/FAIL 판정을 남긴다. |

기본 실행 순서는 P00 → P01 → P02 → P03 → P04 → P05이다. 별도 실행자가 이미 있다면 P04는 P01–P03과 병행할 수 있지만 Chat 계측·하네스 파일을 동시에 수정하지 않는다. 병렬화는 필수가 아니며, 새 작업 생성 요청으로 해석하지 않는다.

## 실행 준비

- [ ] 두 저장소의 시작 SHA와 dirty 파일을 기록한다. 현재 문서 작성 이전의 미관련 변경을 stage하지 않는다.
- [ ] 각 실행자는 공통 설계, 자기 계획, 선행 인계 문서만 먼저 읽는다. 오래된 장문 계획을 모두 복사해 컨텍스트를 소모하지 않는다.
- [ ] 계획의 checkbox는 실제 결과를 확인한 뒤 표시한다. 작업별 인계 보고서를 Chat의 `docs/reports/2026-09-12-capacity-P00-handoff.md`부터 P05까지 같은 규칙으로 만든다.
- [ ] 중간 인계에는 적용 commit, 새 내부 인터페이스, 수행 시험, 실패·skip, 다음 단계 입력을 적는다. 완료 보고와 성능 PASS를 분리한다.

## 공통 작업 종료 기준

변경 전 실패를 재현한 의미 있는 시험이 수정 후 통과해야 한다. 권한·경합·취소·복구 계약을 확인하고 새 실패가 없어야 한다. 자기 검토에서는 문서와 코드 불일치, 트랜잭션의 네트워크 점유, 누락 wake, stale lease, 중복 ACK를 확인한다. 완료를 위해 범위를 계속 넓히거나 성능 시험을 조기 실행하지 않는다.

## Opus 5 max용 전체 실행 요청문

> 이 총괄 계획과 공통 설계를 읽고 P00–P05를 순서대로 수행하라. 기존 completion-progress 구현을 보존하면서 정상 접수 통합, 완료 스케줄링, 자원 분리, Chat 잠금 검증을 완료하라. 각 계획의 파일 범위·입출력·검증 조건을 따르고 실제 결과를 인계 문서에 남겨라. 모델을 바꾸거나 새 작업을 생성할 필요는 없다. 구현이 모두 끝나기 전에는 성능 부하를 실행하지 마라. P05에서는 실패율과 작업량을 함께 평가하고, 목표 미달이면 FAIL과 원인을 보고하라. 요청하지 않은 push·배포는 하지 마라.
