# 동시성 재설계의 코드 기준 대조

2026-09-09에 수행한 읽기 전용 조사와 문서 작성 결과다. 실제 배포 상태와 새 부하 시험 결과는 포함하지 않는다.

## 확인한 Git 상태

| 대상 | 확인 결과 |
|---|---|
| 새 Chat worktree | `/Users/johnhuh619/.codex/worktrees/24ab/relationship-quest-chat`, HEAD `4b3a84ed655bd422149e85cb053619811e5b3276`이며 조사 시작 시 깨끗했다. |
| 감사 Chat worktree | `/private/tmp/rqc-capacity-1-5-20260908`, HEAD `24fb459`, 제품 `675e56d`이며 깨끗했다. |
| 감사 API worktree | `/private/tmp/api-capacity-1-5-20260908`, HEAD 기준 `d5c5260`, 제품 `4873632`이며 status 출력은 비어 있었다. |
| Chat 원격 main | `git ls-remote`와 fetch로 `be000200f471a3c7dcd36e5e174dda8b9d247dc4`를 확인했다. |
| API 원격 main | `git ls-remote`로 `e06f8674e874c5a52e0af62d3cf4b4afc5cbffa6`를 확인했다. 감사가 반영한 main과 같다. |
| Chat 공통 조상 | `git merge-base origin/main 24fb459` 결과는 `f66f545d3942cfdf22d2421778d7194e347bef0d`다. |

현재 Chat 폴더에는 감사 구현이 없다. fetch는 Git object/ref만 갱신했으며 checkout·기존 파일·보호 대상 worktree는 바꾸지 않았다. API 사본을 편집하지 않았으므로 이번 설계 단계에서는 새 API worktree를 만들지 않았다. API 구현 전에 별도 격리 사본을 만든다.

## 차이와 통합 위험

`f66f545..be00020`은 19개 파일의 테스트·검증 script·schema snapshot 정리다. 제품 `src/`·migration 변경은 없다. 최신 main이 감사의 lifecycle·canonical batch 구현을 포함한다고 볼 수 없다. `f66f545..24fb459`에는 lifecycle storage·HTTP·migration 0014, canonical batch, capacity harness·문서가 포함된 79개 파일 변경이 있다. API `e06f867..d5c5260`에는 migration 066·lifecycle consumer·batch/history·capacity 등 40개 파일 변경이 있다.

`git merge-tree --write-tree origin/main 24fb459`로 작업 파일을 변경하지 않는 시험 병합을 수행했다. 종료 코드 1은 다음 충돌을 뜻하며 실제 병합 성공이 아니다.

| 충돌 파일 | 통합 방법 |
|---|---|
| `tests/test_authoring_schema_migration.py` | main에서 삭제하고 감사에서 수정했다. 삭제한 정적 구현 pin을 되살리지 않고 0014 구조 검증을 새 snapshot·fresh migration 시험으로 옮긴다. |
| `tests/test_canary_reset.py` | 새 스키마 기준과 lifecycle 테이블 reset 범위를 함께 보존한다. |
| `tests/test_chat_svc_contract_docs.py` | main의 과도한 구현 pin 제거 방향을 유지하면서 public/internal 계약의 행동 검증을 남긴다. |
| `tests/test_fresh_migration_path.py` | main의 schema snapshot 방식에 lifecycle 0014를 반영하고 실제 PG migration 검증을 유지한다. |

제품 파일에 자동 병합 충돌이 없다는 사실은 테스트 통과나 통합 완료를 의미하지 않는다. snapshot에 0014가 빠진 채 기존 테스트만 통과하는 상황도 차단해야 한다.

## 읽은 자료와 해석

- [구조 감사](</Users/johnhuh619/.codex/artifacts/durable-lifecycle-20260909/architecture-audit-20260909.md>)와 [집계 JSON](</Users/johnhuh619/.codex/artifacts/durable-lifecycle-20260909/architecture-audit-evidence.json>)을 읽었다.
- [기존 결과 보고서](</private/tmp/rqc-capacity-1-5-20260908/docs/durable-lifecycle-results-20260909.md>), [기존 spec](</private/tmp/rqc-capacity-1-5-20260908/docs/superpowers/specs/2026-09-09-durable-call-lifecycle.md>), [기존 plan](</private/tmp/rqc-capacity-1-5-20260908/docs/superpowers/plans/2026-09-09-durable-call-lifecycle.md>)을 읽었다. spec의 상단 pending 문구로 이미 수행한 검증을 미완료로 되돌리지 않았다.
- API `AGENTS.md`, wiki index·아키텍처 ADR·진행 소유권 ADR·ERD 설명을 확인했다. ADR-0017의 과거 Context는 현재 lifecycle 구현과 구분한다. ADR-0003의 영상 재생 설명은 현재 WebRTC 계약 확인을 대신하지 않는다.
- 원본 요청·DB backup·접속정보는 열거나 문서에 복사하지 않았다. 공개 가능한 코드 경로와 집계 수치만 사용했다.

## 코드 대조 위치

| 주제 | 감사 사본에서 확인한 위치 |
|---|---|
| 정상 원격 GET | API `app/services/character/chat_svc.py:384`의 `_is_usable()` 호출을 확인했다. |
| terminal 재조회 | API `app/api/routes/conversation_stream.py:493`의 reconciliation을 확인했다. |
| check 실행 | API `app/services/conversation/finalization_lifecycle.py:354`의 status·identity·unfinished 확인을 확인했다. |
| 과거 run 재구성 | Chat `adapters/storage/postgres/repository.py:362`와 `application/journey.py:166`의 전체 owner_runs planner를 확인했다. |
| load_run | Chat `adapters/storage/postgres/repository.py:553`의 shared aggregate lock과 header/persisted 경로를 확인했다. |
| 전역 admission 범위 | Chat `adapters/storage/postgres/lifecycle.py:185`부터의 accept와 `:504`의 진행 경로를 확인했다. |
| 평가 admission | Chat `migrations/sql/0011_assessment_admission.sql`의 policy lock·COUNT·trigger와 repository의 호출을 확인했다. |
| 유한 대기 누락 | Chat `adapters/http/app.py:300` 및 `bounded_calls.py`의 선택적 max_waiters·timeout을 확인했다. |
| DONE 통계 | Chat `adapters/storage/postgres/repository.py:3029`의 전체 jobs 입력을 확인했다. |

Chat 경로의 공통 prefix는 `/private/tmp/rqc-capacity-1-5-20260908/src/relationship_quest_chat/`이다. line은 감사 기준이며 새 main이나 구현 후 위치로 간주하지 않는다.

## 결과 구분

설계와 단계별 구현·검증 계획 작성은 완료했다. 제품 코드 구현·통합·새 성능 및 장애 검증은 수행하지 않았다. 현재 worktree의 변경은 새 문서뿐이다. 기존 `normal1000-03` FAIL은 그대로이며, high100의 로컬 PASS도 실제 iOS 출시 승인으로 확대하지 않는다.


## v2 추가 코드 대조와 설계 변경

v1 문서 commit은 `fd7b20f`다. v2는 사용자와 논의한 새 문제 정의에 따라 실행·전달 수명 분리를 최우선으로 옮겼다. 기존 부하 수치나 FAIL은 바꾸지 않았다.

Chat 감사 코드 `application/inline_generation.py`의 `InlineGenerationSession.events()`는 `_events()`를 소비하면서 yield하고 finally에서 `aclose()`한다. `_events()`는 provider 결과를 읽고 draft를 yield한 후 다음 소비 때 진행한다. lease 갱신도 같은 루프의 heartbeat 경로에 있다. 이 구조는 소비자 진행과 생성 진행의 결합을 보여준다. 실제 TCP 역압의 전파 범위·기존 실패 기여도는 새 시험 전까지 미확인이다.

v2는 프로세스 소유 실행 owner와 유한 구독을 도입하는 설계다. 수락 후 disconnect를 CLIENT_DISCONNECTED 실패로 바꾸는 기존 동작도 수정 제안에 포함한다. API A0·Chat C7을 첫 구조 묶음으로, V-BP를 첫 검증 gate로 올렸다. 이미 수락한 작업을 observer 취소로 버리지 않고, crash는 기존 lease·attempt fencing으로 추적한다. 새 generation 큐 worker는 만들지 않는다.

이번 개정도 문서만 수정한다. 코드 구현·실제 backpressure 시험·iOS 동작 검증은 아직 수행하지 않았다.


## v3 프로세스·fleet 수용량 계획 추가

v2 문서 commit은 `702cf82`다. v3는 사용자 지적에 따라 프로세스당 SSE 수용량과 fleet 확장을 역압 격리와 동등한 핵심 과제로 추가했다. API 기본 설정은 `chat_stream_max_concurrent_streams=100`, `chat_stream_max_binding_waiters=32`, `chat_stream_http_max_connections=120`, `call_finalization_max_observers=128`이다. `StreamCapacity`는 준비·실제 stream을 함께 request-owner 총량으로 센다. 이 값은 실제 시험 설정 또는 기술적 처리 한계를 뜻하지 않는다.

설계 §9.7, API A6, Chat C8, 검증 V-CAP에 실제 동시 SSE 계측·process 운용 cap·LB 편차·replica 손실·surge/drain·자원별 확장 검증을 추가했다. replica 수나 실측 처리량을 새로 확정하지 않았고 제품·인프라 변경 및 새 부하 시험은 수행하지 않았다.
