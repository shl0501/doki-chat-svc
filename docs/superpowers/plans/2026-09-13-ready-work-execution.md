# Ready Work Execution Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 결과와 실제 구조를 반영해 준비된 명령의 실행 경계를 개선한다.

**Architecture:** 구조 재검토 후 R00의 증거를 입력으로 R01–R03을 수행하고, 모든 구현 뒤 R04에서 clean A/B를 수행한다.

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

## 먼저 읽을 문서

[구조 재검토](/Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat/docs/reports/2026-09-13-execution-architecture-review.md)와 [목표 설계](/Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat/docs/superpowers/specs/2026-09-13-ready-work-execution-design.md)를 먼저 읽는다. 이번에는 메시지 성공률과 종료 p95를 별도 목표로 둔다. 둘 사이의 연결은 binding/command 증거로 확인하며 자동으로 가정하지 않는다.

## 실행 순서

| 단계 | 계획 | 선행 결과 | 핵심 산출물 |
|---|---|---|---|
| R00 | [명령 전체 경로와 소유권 계측](/Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat/docs/superpowers/plans/2026-09-13-00-command-evidence.md) | 현재 코드와 보존 자료를 읽는다. | 요청→명령→실행→완료 연결과 결정적 재현을 만든다. |
| R01 | [자원 수명과 취소 수정](/Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat/docs/superpowers/plans/2026-09-13-01-resource-lifetimes.md) | R00의 caller 목록을 받는다. | close 이전 반환을 막고 중복 예산을 정리한다. |
| R02 | [Chat 준비 명령 실행](/Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat/docs/superpowers/plans/2026-09-13-02-chat-ready-execution.md) | R00의 직렬 배출 재현을 받는다. | 한 건 claim과 기존 용량 내 공정한 실행을 만든다. |
| R03 | [API 명령 공정성과 바인딩 대기](/Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat/docs/superpowers/plans/2026-09-13-03-api-command-fairness.md) | R00·R01 인계를 받는다. | session/end 대기를 구분하고 확인된 공용 큐 차단을 제거한다. |
| R04 | [동결 비교와 최종 판정](/Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat/docs/superpowers/plans/2026-09-13-04-frozen-validation.md) | R00–R03 검토를 끝낸다. | 새 baseline과 개선본의 완전한 비교를 남긴다. |

기본은 직렬 실행이다. R02와 R03은 서로 다른 저장소지만 공통 계측 계약이 고정된 뒤에만 병행할 수 있다. 새 작업·모델 변경은 이 계획이 요청하지 않는다.

## 실행 준비와 완료 조건

- [ ] 두 저장소의 full SHA, dirty 파일, runtime flags, 정책 shadow/enforce 값을 기록한다. API `AGENTS.md`·`llmwiki/index.md`와 해당 ADR을 읽는다.
- [ ] 자기 계획·공통 설계·선행 인계만 먼저 읽고 필요한 구현 파일을 따라간다. 기존 장문 계획을 전부 재실행하지 않는다.
- [ ] 각 변경에 재현 가능한 실패와 보존 계약 검증을 남긴다. import 실패만으로 동작 회귀를 재현했다고 보고하지 않는다.
- [ ] 조건부 변경이 기각되면 원인 미확정 또는 불필요 판정을 적는다. 작업 checkbox와 성능 PASS는 구분한다.
- [ ] 마지막에 baseline 실행을 생략하지 않는다. 필수 자료가 없으면 비교는 INCOMPLETE이며 검증 전체 완료로 표시하지 않는다.

## Opus 5 max용 전체 요청문

> 구조 검토와 공통 설계를 읽고 R00–R04를 수행하라. 이번 목표는 요청·명령 대기와 실제 실행의 수명을 분리하는 것이다. P01/P02의 정확성 개선을 보존하고, R01 확정 결함을 고치며, R02/R03 조건부 변경은 결정적 재현의 근거를 남겨 수행하라. 요청 수나 물리 자원을 늘려 통과시키지 마라. 모든 구현·정확성 검토 뒤 두 소스를 동결하고 새 baseline과 개선본을 같은 하네스로 측정하라. 지연·거절·미시작·ACK 누락을 구분하고 필수 비교가 빠지면 완료라고 보고하지 마라.
