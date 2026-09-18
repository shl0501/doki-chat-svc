# 칩 원장 반영의 서버 측 이전 계획 — 중계에 기대지 않고 원장을 갱신한다

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (- [ ]) syntax for tracking. 태스크는 위에서부터 순서대로 하나씩 진행하고, 태스크가 끝날 때만 검증한다(중간 과잉 검증 금지). push 하지 않는다.

**Goal:** 칩(assessment_ready)의 원장 반영을 클라이언트 GET 중계에서 떼어낸다. api-svc는 클라이언트가 접속하지 않아도 칩을 자기 원장에 반영하고, GET 재생은 칩을 앱에 흘려 보내는 순수 읽기가 된다.

**Architecture:** 새 파이프라인을 만들지 않는다. 양쪽 서비스에 이미 검증된 run-events 인박스가 있다. chat-svc는 outbox(run_events 표)와 claim/ack 내부 엔드포인트(/internal/run-events:*)를 갖추고 있고, api-svc는 그것을 폴링해 수신확인·격리·재시도를 처리하는 소비자 루프(consume_once)를 이미 돌리고 있다. 이 계획은 그 파이프라인에 칩 이벤트 하나를 얹는다. chat-svc 평가 워커가 칩을 durable 이벤트로 발행하는 바로 그 자리에서 outbox에도 칩 이벤트를 발행하고, api-svc 소비자가 그것을 받아 기존 apply_turn_chip으로 원장에 반영한다. 중계 경로의 원장 쓰기는 지운다.

**Tech Stack:** Python 3.12, FastAPI, SQLAlchemy 2.x(async) + Core, PostgreSQL 16, pytest, uv, httpx.

## 배경과 이 선택의 이유

지금 원장은 GET 중계 안에서만 갱신된다. _write_chip_to_ledger의 호출부는 api-svc conversation_stream.py의 중계 루프와 _drain_late_chip 두 자리뿐이고, 백그라운드 갱신 경로는 없다. 그래서 클라이언트가 GET을 열지 못하면 그 턴의 칩은 즉시 반영되지 않고, 다음 턴 칩의 절대 점수가 올 때까지 원장이 낡은 값으로 남는다. GET이 쓰기를 유발한다는 점도 HTTP 의미와 어긋나고, 반영 시점이 클라이언트 행동에 좌우되어 서버 지표와 테스트가 어려워진다.

대안 둘을 검토했고 버렸다.

1. **신규 push 엔드포인트(chat-svc → api-svc):** 인증, 수신확인, 재시도, 격리를 전부 새로 만들어야 한다. 인박스가 이미 갖춘 것들이다.
2. **api-svc 백그라운드 드레인(클라이언트 없이 GET 이벤트 열기):** 폴링 지연이 생기고, 어느 run에 칩이 남아 있는지 모르는 채로 최근 턴을 훑어야 해서 낭비가 크다.

인박스 재사용이 정답에 가깝다. chat-svc의 outbox claim은 FIFO이고 RUN_STATE 선행 제약은 RUN_STATE에만 걸리므로 칩 이벤트는 즉시 claim된다. api-svc의 소비자 루프는 chat_run_events_enabled 플래그와 무관하게 항상 살아 있어, 배포만으로 배선이 완료된다.

## 사용자가 확정한 상위 제약 (어떤 태스크도 어기지 않는다)

1. **api-svc가 점수의 원장이다.** 원장 반영 주체가 클라이언트 중계에서 서버 인박스로 옮겨갈 뿐, 원장의 위치와 스키마는 그대로다.
2. **경계를 넘는 값은 절대 점수다.** 증감 경로를 만들지 않는다.
3. **멱등성은 이중 방어다.** 수신확인(receipt)의 eventId 중복 제거와 apply_turn_chip의 (runId, turnNo) 단조 가드가 둘 다 있다. 같은 칩이 두 번 배달되어도 점수는 한 번만 움직인다.
4. **GET 중계의 칩 릴레이는 유지한다.** 앱 화면은 여전히 GET 재생의 assessment_ready로 게이지를 그린다. 사라지는 것은 중계에 얹힌 원장 쓰기뿐이다.
5. **클라이언트 계약은 바꾸지 않는다.** POST로 발화를 끝까지 받고, GET으로 칩을 받는 흐름은 그대로다.

## Repository Baseline

| 항목 | chat-svc | api-svc |
|---|---|---|
| 경로 | /Users/johnhuh619/projects/relationship-quest-chat | /Users/johnhuh619/projects/api-svc/.worktrees/retire-axes |
| 브랜치 | codex/retire-session-head-shadow | codex/retire-relationship-axes |
| HEAD(계획 시점) | d68fdba3 | 1287ea7 |
| 작업 트리 | 미커밋 존재 — 태스크가 stage하지 않는다 | 재생 경로 수정 4파일 미커밋 — Task 3이 다룬다 |
| 테스트 레인 | .venv/bin/python -m pytest (uv run 동작 안 함) | uv run pytest |
| 마이그레이션 | — | 불필요 (원장 스키마 변경 없음) |

**건드리면 안 되는 미커밋 파일(chat-svc):** docs/runbooks/agent-character-onboarding.md, docs/superpowers/specs/2026-09-04-generation-pipeline-simplification-design.md. outputs/ · _workspace/ · .DS_Store도 stage하지 않는다.

### 이미 있는 것 (새로 만들지 말 것)

| 것 | 위치 | 비고 |
|---|---|---|
| 칩 발행(터미널 이벤트 원본) | chat-svc assessment_worker/loop.py _project_batch → repository.publish_assessment_ready | 턴당 멱등. 이 자리에서 outbox에도 발행한다 |
| run-events outbox | chat-svc adapters/storage/postgres/run_events.py | event_kind에 RUN_STATE 외 종류(GENERATION_TERMINAL) 선례 있음 |
| claim/ack 내부 엔드포인트 | chat-svc adapters/http/run_events.py | HMAC 내부 토큰, bounded call, 4096바이트 본문 한도 |
| api-svc 소비자 루프 | api-svc run_event_consumer.py consume_once · consume_events | finalization worker가 항상 기동. 수신확인(receipt)·격리·release 재시도 내장 |
| 원장 반영 | api-svc app/services/character/affinity_ledger.py apply_turn_chip | pair lock + (runId, turnNo) 단조 가드. 정산과 같은 잠금 |
| run 바인딩 해석 | api-svc run_event_application.py apply_run_event | ChatRunFinalization으로 member×character 해석과 신원 검증이 이미 이 자리에 있다 |

## 배포 순서 계약

**api-svc를 먼저 배포한다(칩 이벤트 kind를 이해하는 쪽), 그다음 chat-svc 발행을 켠다.** 구버전 api-svc가 모르는 이벤트 kind를 claim하면 수신확인을 못 해 격리시키고 chat-svc는 재전송을 반복한다. 이 순서를 지키면 그 상황이 생기지 않는다. chat-svc 발행 뒤 api-svc를 롤백하는 일은 금지로 문서에 적는다.

## Tasks

### Task 1: chat-svc — 칩 발행 시 outbox에 칩 이벤트를 함께 발행한다

- [ ] assessment_worker/loop.py의 _project_batch에서 publish_assessment_ready가 성공한 직후, 같은 칩 내용으로 outbox 이벤트를 발행한다. wire 필드는 기존 RUN_STATE/GENERATION_TERMINAL 관례를 따른다. eventId, digest, ownerId, characterUid, chapterUid, runId, jobId, attempt, turnNo, eventKind="ASSESSMENT_READY", affinity{score, target, rulesVersion, categoryTotals, lastTurn}.
- [ ] 발행은 턴당 멱등이어야 한다. 같은 (runId, turnNo, eventKind)의 outbox 행이 이미 있으면 다시 쓰지 않는다(기존 publish 함수들의 existing 검사 스타일).
- [ ] outbox 발행은 assessment_ready 발행과 같은 트랜잭션에서 이루어야 한다. 둘 다 같은 Postgres에 쓰므로 원자적으로 묶을 수 있고, 두 쓰기 사이 크래시로 화면용 칩만 남고 원장용 outbox 행이 영구히 빠지는 창을 막는다.
- [ ] 킬 스위치용 설정 플래그(예: chip_run_events_publish, 기본 true)를 둔다. 플래그를 끄면 outbox 발행만 멈추고 SSE 칩 발행은 그대로다.
- [ ] claim 순서를 해치지 않는지 확인한다. RUN_STATE 선행 제약은 칩 이벤트에 적용되지 않으므로 별도 정렬 변경이 필요 없다.
- [ ] 테스트: 칩 발행 → outbox 행과 claim wire 응답 검증, 같은 턴 재발행 시 중복 행 없음, 플래그 off 시 outbox 행 없음.
- [ ] 검증: .venv/bin/python -m pytest 관련 파일 전체.

### Task 2: api-svc — 인박스 소비자가 칩을 원장에 반영한다

- [ ] RunEventV1 파서(또는 이벤트 역직렬화)가 ASSESSMENT_READY kind를 받아들이도록 확장한다. RUN_STATE 전용 필드(stateVersion 등)가 칩에 요구되지 않게 와이어 정의를 분리하거나 선택 필드로 둔다. 계약 문서(docs/deployment/platform-api-chat-contract.md 또는 chat-svc 내부 API 문서)에 kind와 필드를 추가한다.
- [ ] apply_run_event에 칩 분기를 둔다. 기존 hint 로직으로 run 바인딩(member×character)을 해석하고 신원을 검증한 뒤, apply_turn_chip을 호출해 원장에 반영한다. receipt 쓰기와 원장 반영은 같은 트랜잭션이어야 한다(기존 구조가 그렇다).
- [ ] 점수 자리가 정수가 아니면 격리(quarantine)로 처리한다. apply_turn_chip의 ValueError를 그대로 흘려 예외로 루프를 막지 않는다.
- [ ] 중복 배달 시나리오를 테스트한다: 같은 eventId 재claim → DUPLICATE, 다른 eventId로 같은 (runId, turnNo) 재배달 → 단조 가드가 버림.
- [ ] 테스트: claim → 반영 → member_character 행 검증, 배달 실패(release) 후 재claim에서 이중 반영 없음.
- [ ] 검증: uv run pytest 관련 파일 전체.

### Task 3: api-svc — 중계 경로의 원장 쓰기를 제거한다

- [ ] _write_chip_to_ledger와 호출부 두 곳(_relay_frames, _drain_late_chip)의 원장 쓰기를 제거한다. _drain_late_chip 자체는 유지한다. 앱이 칩을 받아야 하므로 프레임 릴레이는 남는다.
- [ ] 이 Task는 Task 1·2가 검증을 마친 뒤에만 진행한다. 원장 쓰기가 두 경로에서 중복되는 기간이 있어도 멱등이라 안전하지만, 제거가 먼저면 구버전 chat-svc와의 조합에서 반영이 아예 끊긴다. 순서를 어기지 않는다.
- [ ] 관련 테스트를 갱신한다: GET 재생에 칩 프레임은 그대로 오되 원장 쓰기(apply 호출)가 없음을 단언.
- [ ] 검증: uv run pytest 대상 파일 전체.

### Task 4: 종단 검증 — 클라이언트 없이도 원장이 움직인다

- [ ] 두 서비스를 로컬로 띄운다(chat-svc는 .venv/bin/python, api-svc는 uv run).
- [ ] 한 턴을 진행하고, GET을 열지 않은 상태에서 api-svc 원장에 점수가 반영되었는지 직접 질의로 확인한다.
- [ ] 이후 GET 재생을 열어 칩이 앱까지 도달하는지 확인한다. 프레임과 원장 값이 같은지 대조한다.
- [ ] 같은 턴을 다시 재생해도(재구독) 원장이 변하지 않는지 확인한다(단조 가드).
- [ ] 검증 결과와 쿼리 결과를 보고에 남긴다.

## 이 계획이 다루지 않는 것

- 클라이언트 계약과 GET 재생 프로토콜의 변경: 없다.
- 유예 상수(20초)의 단일화: 별도 작업으로 한다. 이 계획과 무관하다.
