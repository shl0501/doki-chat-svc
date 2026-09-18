# Ordered Turn Result Delivery Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** chat-svc의 확정된 턴 결과를 사용자별 순서대로 api-svc에 영구 전달하고, api-svc가 지연 도착한 결과도 실제 사건 시각에 맞게 projection하도록 만든다.

**Architecture:** chat-svc terminal outbox를 내구성 있는 전달 원장으로 사용한다. `turn-result-delivery-worker`는 서로 다른 `user_id` lane을 병렬 처리하지만 같은 lane에서는 가장 오래된 미완료 event 하나만 claim한다. api-svc는 전달 결과를 멱등하게 적용하고 `ChattingHistory.occurred_at`을 기준으로 타임라인과 마지막 메시지를 계산한다. 실시간 응답은 기존 inline SSE가 계속 담당하며 이 worker는 사용자 응답 경로에 들어가지 않는다.

**Tech Stack:** Python 3.12, asyncio, SQLAlchemy 2.x, PostgreSQL, Alembic, FastAPI, pytest, Docker Compose, AWS ECS/Fargate, Terraform, shell contract tests

**Spec:** `docs/superpowers/specs/2026-09-04-generation-pipeline-simplification-design.md`

## Global Constraints

- chat-svc의 dialogue와 generation event가 생성 결과의 정본이고, api-svc의 `ChattingHistory`는 사용자 타임라인 projection이다.
- inline SSE와 result delivery를 합치지 않는다. SSE는 저지연 전달, outbox는 최종 상태의 내구성 있는 반영을 담당한다.
- worker process는 상태를 메모리에 소유하지 않는다. 재시작 가능한 상태와 순서 정보는 PostgreSQL에만 둔다.
- 서로 다른 `user_id`는 설정된 동시성까지 병렬 처리하고, 같은 `user_id`의 미완료 event는 `(created_at, event_id)` 순서로 하나씩 처리한다.
- retryable 오류는 횟수 제한으로 `DEAD`가 되지 않는다. backoff만 상한을 둔다.
- `DEAD`는 인증, payload, 계약 오류 또는 404 유예 기간 만료처럼 자동 재시도로 회복되지 않는 경우에만 사용한다.
- `FAILED`는 rolling deployment/rollback을 위한 과도기 호환 상태로만 읽는다. 새 코드는 재시도 시 `PENDING`, 영구 실패 시 `DEAD`를 기록한다.
- `created_at`은 projection row가 저장된 시각으로 유지하고, `occurred_at`은 원본 사건 시각으로 사용한다.
- 공개 conversation API의 응답 필드명 `created_at`은 호환성을 위해 유지하되 값은 `occurred_at ?? created_at`으로 반환한다.
- 이 계획에서는 generation-worker와 구형 generation 상태를 제거하지 않는다. 해당 제거는 별도 계획에서 수행한다.
- 기존 작업 트리의 관련 없는 변경과 untracked artifact를 수정하거나 삭제하지 않는다.

## Parallel Execution Contract

### I0. 병렬 작업 전에 동결할 인터페이스

모든 작업자는 아래 이름과 값만 사용한다. 이 계약을 바꾸려면 병렬 작업을 멈추고 coordinator가
계획을 먼저 갱신한다.

| 계약 | 확정값 |
|---|---|
| 운영 role | `turn-result-delivery-worker` |
| console command | `relationship-quest-turn-result-delivery-worker` |
| ECS worker key | `turn-result-delivery` |
| 내부 api-svc 주소 | `http://api.${var.internal_zone_name}:8000` |
| terminal request 시각 | optional ISO-8601 `occurredAt`; 누락 시 api-svc 수신 시각 |
| terminal 성공 outcome | `new`, `replay`, `obsolete` |
| terminal 충돌 code | HTTP 409 + `GENERATION_IDENTITY_CONFLICT` |
| outbox 상태 | `PENDING`, `RUNNING`, `DONE`, 과도기 `FAILED`, `DEAD` |
| user lane 순서 | `(created_at, event_id)` 오름차순 |
| projection 순서 | `(COALESCE(occurred_at, created_at), id)` 오름차순 |
| worker concurrency | process당 4개 user lane |
| 최대 retry backoff | jitter 적용까지 포함한 최종 지연이 60초 이하이며 jitter 범위는 0.8~1.2다. |
| unknown turn 유예 | event 생성 후 5분이다. |

### 작업 DAG

```text
I0 interface freeze
 ├─ API-0: Task 1
 │    ├─ API-READ: Task 2
 │    └─ API-PROJECTION: Task 3 ─┬─ Task 4
 │                              └─ API-DIRECT: Task 5
 ├─ CHAT: Task 6 -> Task 7 -> Task 8
 ├─ INFRA: Task 9
 └─ DEPLOY: Task 10

Task 2 + Task 4 + Task 5 + Task 8 + Task 9 + Task 10
 └─ JOIN: Task 11 -> Task 12
```

Task 2와 Task 3은 Task 1 commit에서 동시에 시작한다. Task 4는 Task 3 branch에서
계속 작업하고, Task 5는 Task 3 commit에서 새 branch를 만들어 Task 4와 동시에 작업한다.
Task 6~8은 같은 chat-svc 파일과 test double을 단계적으로 바꾸므로 한 작업자가 순서대로
수행한다. Task 9와 Task 10은 I0만 소비하므로 애플리케이션 구현과 동시에 시작할 수 있다.

### Worktree와 branch 소유권

병렬 실행을 시작할 때 `superpowers:using-git-worktrees`를 먼저 사용한다. 작업자는 shared
checkout에서 직접 수정하지 않으며 다음 branch/worktree만 소유한다.

| Lane | Branch | Worktree |
|---|---|---|
| API-JOIN | `codex/ordered-delivery-api` | `/Users/johnhuh619/projects/api-svc/.worktrees/api-integration` |
| API-0 | `codex/ordered-delivery-api-schema` | `/Users/johnhuh619/projects/api-svc/.worktrees/api-schema` |
| API-READ | `codex/ordered-delivery-api-read` | `/Users/johnhuh619/projects/api-svc/.worktrees/api-read` |
| API-PROJECTION | `codex/ordered-delivery-api-projection` | `/Users/johnhuh619/projects/api-svc/.worktrees/api-projection` |
| API-DIRECT | `codex/ordered-delivery-api-direct` | `/Users/johnhuh619/projects/api-svc/.worktrees/api-direct` |
| CHAT | `codex/ordered-delivery-chat` | `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/ordered-delivery-chat` |
| INFRA | `codex/ordered-delivery-infra` | `/Users/johnhuh619/projects/infra/.worktrees/ordered-delivery-infra` |
| DEPLOY | `codex/ordered-delivery-deployments` | `/Users/johnhuh619/projects/deployments/.worktrees/ordered-delivery-deployments` |

API-READ와 API-PROJECTION branch는 Task 1 commit을 base로 생성한다. API-DIRECT branch는
Task 3 commit을 base로 생성한다. coordinator만 통합 branch에 commit을 cherry-pick하며,
작업자는 다른 lane의 branch를 merge/rebase하지 않는다.

실행 preflight에서 각 repository의 `git rev-parse --git-dir`,
`git rev-parse --git-common-dir`, `git branch --show-current`을 먼저 기록한다. 현재 checkout의
branch가 서로 다를 수 있으므로 `main`을 가정하지 않고, 사용자가 승인한 각 repository의
현재 HEAD를 base SHA로 고정한다.

Codex native worktree 기능이 있으면 표의 fallback 경로 대신 native workspace를 사용한다.
manual fallback이 필요하면 각 repository에서 `.worktrees`가 `git check-ignore`에
잡히는지 확인한다. 잡히지 않는 repository는 구현 branch를 만들기 전에 `.gitignore`에
`.worktrees/`를 추가하고 그 변경만 별도 preflight commit으로 남긴다.

각 worktree를 만든 직후 해당 lane의 변경 전 baseline을 실행한다. 아래 명령은 표의 manual
fallback 경로 기준이며, native tool을 사용하면 그 tool이 반환한 절대 경로로만 바꾼다.

```bash
cd /Users/johnhuh619/projects/api-svc/.worktrees/api-integration
uv run pytest tests/test_internal_chat_stream.py tests/test_chat_stream_persistence.py tests/routes/test_conversations_api.py tests/services/character_chat/test_send_message.py tests/services/character_chat/test_send_message_photo.py tests/migrations/test_clean_rollout_chain.py -q

cd /Users/johnhuh619/projects/relationship-quest-chat/.worktrees/ordered-delivery-chat
uv run pytest tests/test_terminal_delivery_worker.py tests/test_fresh_migration_path.py -q

cd /Users/johnhuh619/projects/infra/.worktrees/ordered-delivery-infra
terraform fmt -check -recursive terraform
bash tests/chat_worker_contract_test.sh

cd /Users/johnhuh619/projects/deployments/.worktrees/ordered-delivery-deployments
bash tests/deploy_manifest_test.sh
bash tests/render_test.sh
bash tests/env_sync_test.sh
```

한 lane의 baseline이 실패하면 그 lane의 작업을 시작하지 않고 실패 증거를 사용자에게
보고한다. 다른 repository의 독립 lane은 계속 진행할 수 있지만 실패한 lane의 commit을
JOIN에 포함하지 않는다.

### Dispatch 순서

초기에는 다음 네 작업자를 동시에 시작한다.

1. API-0 작업자는 Task 1만 수행하고 commit SHA와 migration test 결과를 반환한다.
2. CHAT 작업자는 Task 6, Task 7, Task 8을 순서대로 수행하며 Task별 commit을 각각
   반환한다.
3. INFRA 작업자는 Task 9만 수행하고 Terraform 변경이나 apply 없이 정적 검증 결과를
   반환한다.
4. DEPLOY 작업자는 Task 10만 수행하고 fixture 기반 test 결과를 반환한다.

Task 1이 끝나면 coordinator가 그 commit을 API-JOIN에 cherry-pick하고, 그 HEAD에서
API-READ와 API-PROJECTION worktree를 생성해 Task 2와 Task 3을 동시에 시작한다. Task 3이
끝나면 coordinator는 다음 두 작업을 동시에 진행한다.

1. 기존 API-PROJECTION 작업자에게 Task 4를 이어서 수행하도록 한다.
2. Task 3 commit에서 API-DIRECT worktree를 만들고 새 작업자에게 Task 5를 맡긴다.

한 시점에는 lane당 한 작업자만 write 권한을 갖는다. 실행 환경의 agent slot이 부족하면
CHAT, INFRA, DEPLOY 순서를 유지할 필요는 없지만 DAG의 dependency는 바꾸지 않는다.

### 파일 충돌 방지 규칙

- API-READ는 `conversation/service.py`, public conversation route와 해당 route test만
  소유한다.
- API-PROJECTION은 `chat_stream/persistence.py`, `chat_stream/ledger.py`, internal
  terminal route, `last_chatting.py`와 해당 test만 소유한다.
- API-DIRECT는 `character_chat/service.py`와 그 두 test만 소유한다.
- CHAT, INFRA, DEPLOY lane은 서로 다른 repository를 소유하므로 동시에 수정할 수 있다.
- 계획/spec 문서는 coordinator만 수정한다.
- 작업자는 `git add .`를 사용하지 않고 해당 Task의 Files 목록만 stage한다.
- 각 Task가 끝나면 commit SHA, 실행한 명령, pass/fail 수, 실제 변경 파일 목록을
  coordinator에게 반환한다.

### 공유 자원 제한

- 병렬 구현 중에는 Terraform `apply`, ECS update, staging migration과 실제 내부
  endpoint 호출을 실행하지 않는다.
- PostgreSQL test는 repository fixture가 만드는 고유 database만 사용한다. 고정 이름의
  local database를 truncate하거나 공유하지 않는다.
- CHAT lane은 `COMPOSE_PROJECT_NAME=ordered-delivery-chat`을 사용한다. api-svc lane에서
  Compose가 필요하면 각각 `ordered-delivery-api-read`,
  `ordered-delivery-api-projection`, `ordered-delivery-api-direct`를 사용하며 host
  port를 공유하지 않는다.
- dependency lockfile과 generated artifact는 이 계획의 write set이 아니므로 작업자가
  갱신하지 않는다.
- coordinator는 반환받은 SHA를 `COMMIT_SHA`에 넣고
  `git show --name-only --format= "$COMMIT_SHA"`로 실제 write set이 Task의 Files 목록
  안에 있는지 검사한다.

### 병렬 합류 게이트

coordinator는 api-svc commit을 Task 1 → Task 2 → Task 3 → Task 4 → Task 5 순서로
cherry-pick한다. Task 2와 Task 3의 write set은 겹치지 않아야 하며, Task 4와 Task 5의
write set도 겹치지 않아야 한다. 예상 밖 공통 파일 변경이 있으면 한쪽 변경을 자동으로
해결하지 않고 원 작업자에게 되돌린다.

각 repository lane의 부분 test가 통과해도 배포하지 않는다. Task 11에서 네 repository의
commit이 모두 합류하고 교차 계약 검증이 끝난 뒤에만 Task 12와 staging rollout으로
진행한다.

---

## Task 1: api-svc에 사건 시각 컬럼을 확장한다

**Files:**

- Create: `/Users/johnhuh619/projects/api-svc/alembic/versions/052_chatting_history_occurred_at.py`
- Modify: `/Users/johnhuh619/projects/api-svc/app/models/chatting/chatting_history.py`
- Create: `/Users/johnhuh619/projects/api-svc/app/services/conversation/timeline.py`
- Create: `/Users/johnhuh619/projects/api-svc/tests/migrations/test_chatting_history_occurred_at_migration.py`
- Modify: `/Users/johnhuh619/projects/api-svc/tests/migrations/test_clean_rollout_chain.py`

**Parallelization:**

- Lane: API-0.
- Depends on: I0 only.
- Produces: nullable `ChattingHistory.occurred_at: datetime | None`,
  `logical_time_sql() -> ColumnElement[datetime]`, and
  `logical_time(ChattingHistory) -> datetime`.
- Unblocks: Task 2 and Task 3.

- [ ] **Step 1: migration 계약 테스트를 먼저 작성한다**

`test_chatting_history_occurred_at_migration.py`에 다음 세 가지를 검증한다.

`tests/migrations/test_chatting_history_occurred_at_migration.py`는 기존 migration test의
`migration_db`, `_upgrade`, `_downgrade`, `_rows` helper를 그대로 사용한다.
`051_notice_config`까지 올린 뒤 voice → character → member → member_character →
chatting_room FK graph와 기존 `chatting_history` row를 생성하고 다음 세 test를 둔다.

- `test_upgrade_backfills_existing_history_occurrence`: 운영 명령과 같은 `upgrade head` 후 기존 row의
  `occurred_at == created_at`인지 검증한다.
- `test_upgrade_creates_logical_timeline_index`: `pg_indexes`에
  `ix_chatting_history_room_occurred_id`가 있고 column 순서가
  `chatting_room_id, occurred_at, id`인지 검증한다.
- `test_downgrade_removes_history_occurrence`: `051_notice_config`로 downgrade한 뒤
  컬럼과 새 index가 모두 사라졌는지 검증한다.

- [ ] **Step 2: migration 테스트가 실패하는지 확인한다**

Run:

```bash
cd /Users/johnhuh619/projects/api-svc/.worktrees/api-schema
uv run pytest tests/migrations/test_chatting_history_occurred_at_migration.py tests/migrations/test_clean_rollout_chain.py -q
```

Expected: revision `052_chatting_history_occurred_at`이 없거나 `occurred_at` 컬럼이 없어 FAIL.

- [ ] **Step 3: expand migration을 구현한다**

새 revision은 현행 단일 head인 `051_notice_config`를 parent로 사용한다. `depends_on`으로
별도 branch를 연결하지 않는다. 운영 중인 구형 코드와 호환되도록 nullable로 추가하고 기존
row만 backfill한다.

```python
revision = "052_chatting_history_occurred_at"
down_revision = "051_notice_config"


def upgrade() -> None:
    op.add_column(
        "chatting_history",
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.execute(
        "UPDATE chatting_history SET occurred_at = created_at "
        "WHERE occurred_at IS NULL"
    )
    op.create_index(
        "ix_chatting_history_room_occurred_id",
        "chatting_history",
        ["chatting_room_id", "occurred_at", "id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_chatting_history_room_occurred_id",
        table_name="chatting_history",
    )
    op.drop_column("chatting_history", "occurred_at")
```

`test_clean_rollout_chain.py`의 최신 revision 기대값도 `052_chatting_history_occurred_at`로
바꾸고 Alembic script directory의 실제 head가 이 revision 하나뿐인지 검증한다.

- [ ] **Step 4: ORM 모델을 확장한다**

`ChattingHistory`에 다음 컬럼을 추가한다. server default를 추가하지 않아 사건 시각을 모르는 구형 writer가 거짓 시각을 기록하지 않게 한다.

```python
occurred_at: Mapped[datetime | None] = mapped_column(
    DateTime(timezone=True),
    nullable=True,
)
```

테이블 인덱스에는
`Index("ix_chatting_history_room_occurred_id", "chatting_room_id", "occurred_at", "id")`를
반영한다.

`timeline.py`에는 후속 병렬 작업이 함께 사용하는 두 helper를 이 작업에서 확정한다.

```python
from datetime import datetime

from sqlalchemy import func
from sqlalchemy.sql.elements import ColumnElement

from app.models.chatting.chatting_history import ChattingHistory


def logical_time_sql() -> ColumnElement[datetime]:
    return func.coalesce(
        ChattingHistory.occurred_at,
        ChattingHistory.created_at,
    )


def logical_time(history: ChattingHistory) -> datetime:
    return history.occurred_at or history.created_at
```

- [ ] **Step 5: migration과 모델 테스트를 통과시킨다**

Run:

```bash
cd /Users/johnhuh619/projects/api-svc/.worktrees/api-schema
uv run pytest tests/migrations/test_chatting_history_occurred_at_migration.py tests/migrations/test_clean_rollout_chain.py -q
uv run pytest tests/models -q
```

Expected: PASS.

- [ ] **Step 6: api-svc 변경을 커밋한다**

```bash
cd /Users/johnhuh619/projects/api-svc/.worktrees/api-schema
git add alembic/versions/052_chatting_history_occurred_at.py app/models/chatting/chatting_history.py app/services/conversation/timeline.py tests/migrations/test_chatting_history_occurred_at_migration.py tests/migrations/test_clean_rollout_chain.py
git commit -m "feat(chat): add logical occurrence time"
```

---

## Task 2: api-svc 타임라인 읽기를 `(occurred_at, id)` keyset으로 바꾼다

**Files:**

- Modify: `/Users/johnhuh619/projects/api-svc/app/services/conversation/service.py`
- Modify: `/Users/johnhuh619/projects/api-svc/app/api/routes/conversations.py`
- Modify: `/Users/johnhuh619/projects/api-svc/tests/routes/test_conversations_api.py`

**Parallelization:**

- Lane: API-READ.
- Depends on: Task 1 commit.
- Consumes: `logical_time_sql`, `logical_time`, and nullable `occurred_at`.
- Produces: compound cursor payload `{"occurred_at": str, "id": int}` while accepting legacy
  `{"id": int}`.
- Parallel with: Task 3.
- Forbidden files: internal terminal route, chat-stream persistence/ledger, character-chat service.

- [ ] **Step 1: 늦게 삽입된 row와 동률 cursor 테스트를 작성한다**

`tests/routes/test_conversations_api.py`에 다음 세 사례를 추가한다.

- `test_messages_are_ordered_by_occurrence_not_insert_time`: `occurred_at`은 순서대로지만
  `created_at`은 역순인 두 row를 넣고 응답이 `occurred_at` 순서인지 검증한다.
- `test_cursor_uses_occurrence_time_and_id_as_a_compound_key`: 같은 `occurred_at`을 가진 세
  row를 두 페이지로 조회해 모든 id가 정확히 한 번씩, id 오름차순으로 반환되는지 검증한다.
- `test_messages_fall_back_to_created_at_when_occurrence_is_null`: 구형 nullable row가
  `created_at`으로 정렬되고 응답의 `created_at`에도 그 값이 노출되는지 검증한다.
- `test_legacy_id_only_cursor_remains_valid`: 배포 전에 발급한 `{"id": 2}` cursor로도
  같은 과거 page를 조회할 수 있는지 검증한다.
- compound cursor의 id가 없거나 다른 room row를 가리키거나 payload 시각이 실제 row의
  논리 시각과 다르면 invalid cursor인지 검증한다.
- boolean, fractional number, infinity와 PostgreSQL signed BIGINT 범위를 벗어난 id가
  모두 기존 invalid cursor 응답인지 검증한다.
- `test_call_lifecycle_preserves_marker_occurrence`: call-start와 call-end history의
  `occurred_at`이 각각 `VideoChatting.started_at`과 `ended_at`인지 검증한다.

- [ ] **Step 2: 새 테스트의 실패를 확인한다**

Run:

```bash
cd /Users/johnhuh619/projects/api-svc/.worktrees/api-read
uv run pytest tests/routes/test_conversations_api.py -q
```

Expected: 현행 `created_at`/`id` 정렬과 id-only cursor 때문에 FAIL.

- [ ] **Step 3: 선행 작업의 공용 논리 시각 helper를 사용한다**

`app.services.conversation.timeline`에서 `logical_time_sql`과 `logical_time`을
import한다. 이 작업에서는 `timeline.py`를 수정하지 않는다. 따라서 Task 3과 같은
api-svc base commit에서 병렬 작업할 수 있다.

- [ ] **Step 4: service의 목록과 pagination을 compound keyset으로 변경한다**

`list_messages` 입력을 `cursor_occurred_at: datetime | None`와
`cursor_id: int | None` 쌍으로 바꾸고 다음 predicate를 적용한다. id-only 구형
cursor이면 같은 room의 cursor row를 id로 조회해 `logical_time(row)`을 복원한다.
compound cursor도 같은 row를 조회하여 room 소유권과 payload 시각이 실제
`logical_time(row)`과 같은지 검증한다. row가 없거나 다른 room이거나 시각이 다르면 invalid
cursor다.

```python
order_time = logical_time_sql()
if cursor_occurred_at is not None and cursor_id is not None:
    statement = statement.where(
        tuple_(order_time, ChattingHistory.id)
        < tuple_(cursor_occurred_at, cursor_id)
    )

statement = statement.order_by(order_time.desc(), ChattingHistory.id.desc())
```

next cursor는 다음 구조로 인코딩한다.

```python
next_cursor = encode_cursor(
    {
        "occurred_at": logical_time(last_row).isoformat(),
        "id": last_row.id,
    }
)
```

`list_conversations`의 preview와 `last_message_at`도 `logical_time_sql()` 내림차순으로 가장 최신 row를 고른다.
같은 파일에 있는 call marker writer에는 `call_start.occurred_at = call.started_at`과
`call_end.occurred_at = call.ended_at`을 설정한다.

- [ ] **Step 5: route가 opaque cursor를 검증하고 논리 시각을 반환하게 한다**

```python
cursor_payload = decode_cursor(cursor) if cursor else None
cursor_occurred_at = (
    datetime.fromisoformat(cursor_payload["occurred_at"])
    if cursor_payload
    else None
)
cursor_id = int(cursor_payload["id"]) if cursor_payload else None
```

`id` 누락, timezone 없는 새 시각, 잘못된 id는 기존 invalid cursor 응답으로 매핑한다.
id는 boolean이나 float를 허용하지 않는 실제 정수여야 하며 PostgreSQL signed BIGINT의 양수
범위(`1..2**63-1`) 안이어야 한다. JSON의 `Infinity`, 범위 초과와 변환 오류는 모두 400으로
매핑한다.
`occurred_at`만 누락된 id-only payload는 위 호환 경로로 보낸다. 응답 DTO의
`created_at`에는 `logical_time(message)`를 넣는다.

- [ ] **Step 6: conversation route 테스트를 통과시킨다**

Run:

```bash
cd /Users/johnhuh619/projects/api-svc/.worktrees/api-read
uv run pytest tests/routes/test_conversations_api.py -q
```

Expected: PASS. page 간 중복/누락이 없고 늦게 저장된 과거 event가 실제 위치에 표시됨.

- [ ] **Step 7: api-svc 변경을 커밋한다**

```bash
cd /Users/johnhuh619/projects/api-svc/.worktrees/api-read
git add app/services/conversation/service.py app/api/routes/conversations.py tests/routes/test_conversations_api.py
git commit -m "fix(chat): order timeline by event occurrence"
```

---

## Task 3: terminal projection이 원본 사건 시각을 보존하게 한다

**Files:**

- Modify: `/Users/johnhuh619/projects/api-svc/app/api/routes/internal_chat_stream.py`
- Modify: `/Users/johnhuh619/projects/api-svc/app/services/chat_stream/persistence.py`
- Create: `/Users/johnhuh619/projects/api-svc/app/services/conversation/last_chatting.py`
- Modify: `/Users/johnhuh619/projects/api-svc/tests/test_internal_chat_stream.py`
- Modify: `/Users/johnhuh619/projects/api-svc/tests/test_chat_stream_persistence.py`
- Modify: `/Users/johnhuh619/projects/api-svc/tests/test_opening_stream.py`

**Parallelization:**

- Lane: API-PROJECTION.
- Depends on: Task 1 commit.
- Consumes: `logical_time(ChattingHistory) -> datetime`.
- Produces: optional `TerminalDeliveryBody.occurred_at`,
  기존 `persist_terminal` 함수의 새 keyword-only parameter `occurred_at: datetime`, and
  `advance_last_chatting(AsyncSession, ChattingRoom, ChattingHistory) -> None`.
- Unblocks: Task 4 and Task 5.
- Parallel with: Task 2.
- Forbidden files: public conversation route/service and character-chat service.

- [ ] **Step 1: terminal event 시각과 최신 포인터의 회귀 테스트를 작성한다**

`tests/test_chat_stream_persistence.py`에 다음 동작을 고정한다.

- `test_output_ready_uses_turn_time_for_user_and_event_time_for_character`: user history의
  `occurred_at`은 `ChatStreamTurn.created_at`, character history는 요청으로 받은
  `2026-09-04T09:30:00Z`인지 검증한다.
- `test_late_old_projection_does_not_rewind_last_chatting_id`: `t2` history를 마지막
  포인터로 둔 후 `t1` terminal을 projection해도 포인터가 `t2` row인지 검증한다.
- `test_equal_occurrence_time_advances_last_chatting_by_id`: 사건 시각이 같으면 더 큰 id가
  마지막 포인터가 되는지 검증한다.
- `test_terminal_projection_logs_event_to_commit_lag`: terminal `occurredAt`과 persistence
  commit 직전 clock의 차이가 음수가 아닌 millisecond 값으로 structured log에 기록되는지
  검증한다.
- offset 없는 `occurredAt`은 persistence 전에 HTTP 422로 거절하고, 미래의 offset-aware
  `occurredAt`은 projection 후 `projection_lag_ms=0`으로 기록하는지 검증한다.
- `tests/test_opening_stream.py`의 direct `persist_terminal` 호출도 명시적인 사건 시각을
  전달해 required persistence contract를 따른다.

- [ ] **Step 2: 실패를 확인한다**

Run:

```bash
cd /Users/johnhuh619/projects/api-svc/.worktrees/api-projection
uv run pytest tests/test_chat_stream_persistence.py tests/test_internal_chat_stream.py -q
```

Expected: request body가 `occurredAt`을 받지 않고 마지막 삽입 row를 무조건 `last_chatting_id`로 설정해 FAIL.

- [ ] **Step 3: 내부 delivery 계약을 호환 가능하게 확장한다**

`TerminalDeliveryBody`에 다음 field를 추가한다. 첫 배포에서는 구형 sender를 허용하기 위해 optional로 두고, 값이 없으면 endpoint 수신 시각을 사용한다.

```python
occurred_at: datetime | None = Field(default=None, alias="occurredAt")
```

값이 존재하면 timezone offset이 있어야 하며, offset-naive 값은 Pydantic validation에서
거절하여 persistence나 post-commit logging에 도달하지 않게 한다.

route에서 한 번만 fallback을 계산해 persistence로 전달한다.

```python
occurred_at = body.occurred_at or datetime.now(UTC)
```

계산한 값을 기존 `persist_terminal` 호출의 새 keyword argument
`occurred_at=occurred_at`으로 전달한다.

- [ ] **Step 4: 논리적으로 최신인 row만 마지막 메시지 포인터로 승격한다**

`last_chatting.py`에 room row lock을 전제로 한 helper를 추가한다. 논리 시각 비교는
Task 1의 `logical_time`을 import한다.

```python
async def advance_last_chatting(
    session: AsyncSession,
    room: ChattingRoom,
    candidate: ChattingHistory,
) -> None:
    await session.flush()
    current = (
        await session.get(ChattingHistory, room.last_chatting_id)
        if room.last_chatting_id is not None
        else None
    )
    if current is None or (
        logical_time(current),
        current.id,
    ) < (
        logical_time(candidate),
        candidate.id,
    ):
        room.last_chatting_id = candidate.id
```

`persist_terminal`이 이미 잡는 room `FOR UPDATE` lock 안에서 이 helper를 호출한다. `output_ready` history는 다음 시각을 기록한다.

```python
user_history.occurred_at = turn.created_at
for character_history in character_histories:
    character_history.occurred_at = occurred_at
await advance_last_chatting(session, room, final_character_history)
```

internal route는 persistence 성공 직후 다음 값을 기존 structured log extra에 추가한다.

```python
projection_lag_ms = max(
    0,
    round((datetime.now(UTC) - occurred_at).total_seconds() * 1000),
)
```

- [ ] **Step 5: projection 테스트를 통과시킨다**

Run:

```bash
cd /Users/johnhuh619/projects/api-svc/.worktrees/api-projection
uv run pytest tests/test_chat_stream_persistence.py tests/test_internal_chat_stream.py tests/test_opening_stream.py -q
```

Expected: PASS. 중복 terminal replay는 history를 추가하지 않고 같은 결과를 반환함.

- [ ] **Step 6: api-svc 변경을 커밋한다**

```bash
cd /Users/johnhuh619/projects/api-svc/.worktrees/api-projection
git add app/api/routes/internal_chat_stream.py app/services/chat_stream/persistence.py app/services/conversation/last_chatting.py tests/test_internal_chat_stream.py tests/test_chat_stream_persistence.py tests/test_opening_stream.py
git commit -m "fix(chat): preserve terminal event time"
```

---

## Task 4: api-svc가 obsolete attempt와 계약 충돌을 구분하게 한다

**Files:**

- Modify: `/Users/johnhuh619/projects/api-svc/app/api/routes/internal_chat_stream.py`
- Modify: `/Users/johnhuh619/projects/api-svc/app/services/chat_stream/ledger.py`
- Modify: `/Users/johnhuh619/projects/api-svc/app/services/chat_stream/persistence.py`
- Modify: `/Users/johnhuh619/projects/api-svc/tests/test_internal_chat_stream.py`

**Parallelization:**

- Lane: API-PROJECTION continuation.
- Depends on: Task 3 commit.
- Consumes: Task 3의 terminal request/persistence contract.
- Produces: `AttemptBindingOutcome.CURRENT|OBSOLETE`와
  `GenerationIdentityConflict`.
- Parallel with: Task 5.
- Forbidden files: character-chat service와 그 test.

- [ ] **Step 1: 기계 판독 가능한 결과 테스트를 작성한다**

`tests/test_internal_chat_stream.py`의 기존 stale/conflict fixture를 재사용해 다음을
검증한다.

- attempt 2가 먼저 반영된 뒤 attempt 1을 전달하면 HTTP 200과
  `{"outcome": "obsolete"}`를 반환하고 history 수가 늘지 않는다.
- attempt 1이 이미 다른 `generation_job_id`에 결합되어 있으면 HTTP 409와
  `detail.code == "GENERATION_IDENTITY_CONFLICT"`를 반환한다.

기존 정상 신규/중복 결과는 각각 `new`/`replay`를 유지한다.

- [ ] **Step 2: 현행 generic 409 동작 때문에 실패하는지 확인한다**

Run:

```bash
cd /Users/johnhuh619/projects/api-svc/.worktrees/api-projection
uv run pytest tests/test_internal_chat_stream.py -q
```

Expected: stale attempt가 generic 409이거나 detail 문자열만 반환해 FAIL.

- [ ] **Step 3: attempt binding 결과를 명시적인 enum으로 만든다**

`ledger.py`에서 exception 문자열을 해석하지 않도록 결과와 오류를 구분한다.

```python
class AttemptBindingOutcome(StrEnum):
    CURRENT = "current"
    OBSOLETE = "obsolete"


class GenerationIdentityConflict(Exception):
    pass
```

현재 row보다 작은 attempt는 `OBSOLETE`를 반환한다. 같은 attempt인데 job/run identity가 다르거나 허용되지 않은 attempt jump는 `GenerationIdentityConflict`를 발생시킨다.

- [ ] **Step 4: endpoint 응답을 명확히 매핑한다**

`_ensure_attempt_bound`의 반환값이 `OBSOLETE`이면 즉시
`TerminalDeliveryResponse(outcome="obsolete")`를 반환한다.
`GenerationIdentityConflict`는 HTTP 409와 다음 detail로 매핑한다.

```python
detail = {
    "code": "GENERATION_IDENTITY_CONFLICT",
    "message": str(exc),
}
```

409 전체를 obsolete로 취급하지 않으며, obsolete는 history/finalize side effect 없이 성공 acknowledge한다.

- [ ] **Step 5: 내부 endpoint 테스트를 통과시킨다**

Run:

```bash
cd /Users/johnhuh619/projects/api-svc/.worktrees/api-projection
uv run pytest tests/test_internal_chat_stream.py -q
```

Expected: PASS.

- [ ] **Step 6: api-svc 변경을 커밋한다**

```bash
cd /Users/johnhuh619/projects/api-svc/.worktrees/api-projection
git add app/api/routes/internal_chat_stream.py app/services/chat_stream/ledger.py app/services/chat_stream/persistence.py tests/test_internal_chat_stream.py
git commit -m "fix(chat): classify obsolete terminal attempts"
```

---

## Task 5: api-svc의 direct character writer가 사건 시각을 기록하게 한다

**Files:**

- Modify: `/Users/johnhuh619/projects/api-svc/app/services/character_chat/service.py`
- Modify: `/Users/johnhuh619/projects/api-svc/tests/services/character_chat/test_send_message.py`
- Modify: `/Users/johnhuh619/projects/api-svc/tests/services/character_chat/test_send_message_photo.py`

**Parallelization:**

- Lane: API-DIRECT.
- Depends on: Task 3 commit.
- Consumes: Task 1의 `occurred_at` model과 Task 3의
  `advance_last_chatting`.
- Produces: direct text/photo history의 사건 시각과 논리적 최신 포인터 갱신.
- Parallel with: Task 4.
- Forbidden files: internal terminal route와 chat-stream persistence/ledger.

- [ ] **Step 1: direct event별 사건 시각 테스트를 추가한다**

- direct 사용자 메시지는 service가 요청 처리를 시작한 시각을 사용한다.
- 캐릭터 텍스트 segment는 해당 응답을 확정한 시각을 공유한다.
- 사진 메시지는 사진 event가 생성된 시각을 사용한다.
- 마지막 메시지 포인터는 `advance_last_chatting` 규칙을 따른다.

```python
assert user_history.occurred_at == request_received_at
assert {row.occurred_at for row in character_rows} == {response_committed_at}
assert photo_history.occurred_at == photo_created_at
```

- [ ] **Step 2: 빠진 writer가 드러나는지 확인한다**

Run:

```bash
cd /Users/johnhuh619/projects/api-svc/.worktrees/api-direct
uv run pytest tests/services/character_chat/test_send_message.py tests/services/character_chat/test_send_message_photo.py -q
```

Expected: `occurred_at`이 `None`인 writer 때문에 FAIL.

- [ ] **Step 3: 모든 생성 지점에 명시적 사건 시각을 넣는다**

한 논리 event에서 여러 segment를 만들 때 `datetime.now(UTC)`를 row마다 부르지 않는다.
`request_received_at`을 user row에 설정하고, `committed_at = datetime.now(UTC)`를 한 번
계산해 같은 응답의 모든 character segment에 설정한다. photo row에는 photo plan을 확정한
시각을 설정한다.

history를 쓰기 전에 `ChattingRoom`을 `SELECT FOR UPDATE`로 다시 읽는다. 기존
`last_chatting_id = row.id` 직접 대입은 Task 3이 제공한 `advance_last_chatting` 호출로
교체한다.

- [ ] **Step 4: 관련 service 테스트를 통과시킨다**

Run:

```bash
cd /Users/johnhuh619/projects/api-svc/.worktrees/api-direct
uv run pytest tests/services/character_chat/test_send_message.py tests/services/character_chat/test_send_message_photo.py -q
```

Expected: PASS.

- [ ] **Step 5: api-svc 변경을 커밋한다**

```bash
cd /Users/johnhuh619/projects/api-svc/.worktrees/api-direct
git add app/services/character_chat/service.py tests/services/character_chat/test_send_message.py tests/services/character_chat/test_send_message_photo.py
git commit -m "fix(chat): stamp direct history event times"
```

---

## Task 6: chat-svc outbox를 사용자별 ordered lane으로 바꾼다

**Files:**

- Create: `/Users/johnhuh619/projects/relationship-quest-chat/migrations/versions/0003_ordered_terminal_delivery.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/src/relationship_quest_chat/adapters/storage/postgres/schema.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/src/relationship_quest_chat/domain/turn_output.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/src/relationship_quest_chat/ports/terminal_delivery_repository.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/src/relationship_quest_chat/adapters/storage/postgres/repository.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/src/relationship_quest_chat/adapters/storage/in_memory.py`
- Create: `/Users/johnhuh619/projects/relationship-quest-chat/tests/test_ordered_terminal_delivery_postgres.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/tests/test_terminal_delivery_worker.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/tests/test_fresh_migration_path.py`

**Parallelization:**

- Lane: CHAT.
- Depends on: I0 only.
- Produces: five-state outbox, 사용자별 head claim, partial unique index,
  `retry_terminal_delivery_job`, `dead_letter_terminal_delivery_job`, and
  `terminal_delivery_queue_snapshot`.
- Unblocks: Task 7.
- Sequential constraint: Task 6~8은 같은 repository contract와 worker test double을
  변경하므로 같은 작업자가 연속 수행한다.

- [ ] **Step 1: ordered claim과 fencing 테스트를 먼저 작성한다**

PostgreSQL contract test는 실제로 두 repository instance를 만들고 blocking repository
호출을 `asyncio.to_thread`로 감싸 동시에 claim한다. 다음 test를 작성한다.

- `test_claims_only_oldest_unresolved_event_per_user`: u1 event 두 개와 u2 event 하나를
  넣고 두 claimant의 합집합이 u1의 첫 event와 u2 event만 포함하는지 검증한다.
- `test_next_user_event_waits_for_retrying_head`: u1 첫 event를 60초 뒤 `PENDING`으로
  돌리면 u1 둘째 event가 claim되지 않는지 검증한다.
- `test_dead_head_unblocks_next_event`: u1 첫 event를 `DEAD`로 옮긴 뒤 u1 둘째 event가
  claim되는지 검증한다.
- `test_stale_claim_version_cannot_complete_retry_or_dead_letter`: stale fencing token으로
  세 상태 전이를 호출해도 현재 `RUNNING` claim이 바뀌지 않는지 검증한다.
- `test_queue_snapshot_reports_lane_health`: 세 pending row, 두 ready user lane, 한 active
  lane에서 pending=3, ready=2, active=1과 oldest unresolved/blocked age를 검증한다.

- [ ] **Step 2: 새 repository 계약 테스트가 실패하는지 확인한다**

Run:

```bash
cd /Users/johnhuh619/projects/relationship-quest-chat/.worktrees/ordered-delivery-chat
uv run pytest tests/test_ordered_terminal_delivery_postgres.py tests/test_terminal_delivery_worker.py -q
```

Expected: 같은 사용자의 두 row가 동시에 claim되거나 `DEAD`/새 repository method가 없어 FAIL.

- [ ] **Step 3: 호환 가능한 outbox migration을 작성한다**

`0003_ordered_terminal_delivery.py`는 다음 순서로 적용한다.

```python
revision = "0003_ordered_terminal_delivery"
down_revision = "0002_free_chat"


def upgrade() -> None:
    op.drop_constraint(
        "ck_terminal_delivery_jobs_status",
        "terminal_delivery_jobs",
        schema="runtime",
        type_="check",
    )
    op.create_check_constraint(
        "ck_terminal_delivery_jobs_status",
        "terminal_delivery_jobs",
        "status IN ('PENDING', 'RUNNING', 'DONE', 'FAILED', 'DEAD')",
        schema="runtime",
    )
    op.execute(
        "UPDATE runtime.terminal_delivery_jobs "
        "SET status = 'PENDING' "
        "WHERE status = 'FAILED' AND next_retry_at IS NOT NULL"
    )
    op.execute(
        "UPDATE runtime.terminal_delivery_jobs "
        "SET status = 'DEAD' "
        "WHERE status = 'FAILED' AND next_retry_at IS NULL"
    )
    op.execute(
        "UPDATE runtime.terminal_delivery_jobs "
        "SET status = 'PENDING', lease_expires_at = NULL "
        "WHERE status = 'RUNNING'"
    )
    op.create_index(
        "uq_terminal_delivery_running_user",
        "terminal_delivery_jobs",
        ["user_id"],
        unique=True,
        schema="runtime",
        postgresql_where=sa.text("status = 'RUNNING'"),
    )
```

기존 `idx_terminal_delivery_jobs_sweep`도 drop/recreate하여 partial predicate를
`status IN ('PENDING','RUNNING','FAILED')`로 좁힌다. `DEAD` row가 누적돼도 claim/recovery
index를 비대하게 만들지 않기 위해서다.

rollback은 두 index를 제거하고 `DEAD`를 `FAILED`로 변환한 뒤 기존 네 상태 constraint와
`status <> 'DONE'` sweep index를 복구한다. metadata schema도 동일한 five-state
constraint, unresolved-only sweep index와 partial unique index를 가져야 한다.

- [ ] **Step 4: repository port의 상태 전이를 분리한다**

```python
class TerminalDeliveryStatus(StrEnum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    DONE = "DONE"
    FAILED = "FAILED"  # rolling compatibility read only
    DEAD = "DEAD"


@dataclass(frozen=True)
class TerminalDeliveryQueueSnapshot:
    pending_count: int
    ready_lane_count: int
    active_lane_count: int
    oldest_unresolved_age_seconds: float | None
    oldest_blocked_lane_age_seconds: float | None


def retry_terminal_delivery_job(
    self,
    event_id: int,
    *,
    claim_version: int,
    error_code: str,
    retry_delay_seconds: float,
) -> None:
    raise NotImplementedError


def dead_letter_terminal_delivery_job(
    self,
    event_id: int,
    *,
    claim_version: int,
    error_code: str,
) -> None:
    raise NotImplementedError


def terminal_delivery_queue_snapshot(self) -> TerminalDeliveryQueueSnapshot:
    raise NotImplementedError
```

새 retry method는 `status='PENDING'`, `next_retry_at=now()+delay`, lease clear를 기록한다. dead-letter method는 `status='DEAD'`, retry/lease clear를 기록한다.
`terminal_delivery_queue_snapshot`은 unresolved user head CTE를 재사용해 pending row 수,
현재 claim 가능한 lane 수, `RUNNING` lane 수, 가장 오래된 unresolved event age와
`RUNNING` 또는 미래 retry 시각 때문에 막힌 가장 오래된 head age를 계산한다.

- [ ] **Step 5: PostgreSQL claim을 user head 선출 방식으로 구현한다**

후보는 다음 조건을 모두 만족해야 한다.

1. 현재 row가 `PENDING` 또는 과도기 `FAILED`이고 retry 시각이 도래했다.
2. 같은 `user_id`에 `(created_at, event_id)`가 더 앞선 `PENDING`, `RUNNING`, `FAILED` row가 없다.
3. `DONE`, `DEAD`는 lane을 막지 않는다.
4. `FOR UPDATE SKIP LOCKED`로 batch를 선출한다.
5. `RUNNING` 전환 때 `claim_version`을 증가시키며 partial unique index가 경쟁 claim을 최종 방어한다.

핵심 predicate는 다음과 같다.

```python
older = terminal_delivery_jobs.alias("older")
unresolved = ("PENDING", "RUNNING", "FAILED")
head_predicate = ~exists(
    select(1).where(
        older.c.user_id == terminal_delivery_jobs.c.user_id,
        older.c.status.in_(unresolved),
        tuple_(older.c.created_at, older.c.event_id)
        < tuple_(
            terminal_delivery_jobs.c.created_at,
            terminal_delivery_jobs.c.event_id,
        ),
    )
)
```

과도기 `FAILED`의 `next_retry_at IS NULL`도 한 번 claim한다. 새 worker가 전송해 성공하면 `DONE`, permanent 오류면 `DEAD`, retryable 오류면 `PENDING`으로 정규화하므로 lane을 영구 차단하지 않는다.

- [ ] **Step 6: in-memory repository가 같은 계약을 구현하게 한다**

테스트 adapter도 user별 unresolved head를 먼저 구한 뒤 전체 head를
`(created_at, event_id)` 순서로 최대 `batch`개 claim한다. 전역 event-id 정렬을 사용하지
않고 PostgreSQL과 같은 queue snapshot을 반환한다.

- [ ] **Step 7: migration과 repository 테스트를 통과시킨다**

Run:

```bash
cd /Users/johnhuh619/projects/relationship-quest-chat/.worktrees/ordered-delivery-chat
uv run pytest tests/test_ordered_terminal_delivery_postgres.py tests/test_terminal_delivery_worker.py tests/test_fresh_migration_path.py -q
```

Expected: PASS. 동시 claim에서도 사용자당 `RUNNING` row가 하나뿐임.

- [ ] **Step 8: chat-svc 변경을 커밋한다**

```bash
cd /Users/johnhuh619/projects/relationship-quest-chat/.worktrees/ordered-delivery-chat
git add migrations/versions/0003_ordered_terminal_delivery.py src/relationship_quest_chat/adapters/storage/postgres/schema.py src/relationship_quest_chat/domain/turn_output.py src/relationship_quest_chat/ports/terminal_delivery_repository.py src/relationship_quest_chat/adapters/storage/postgres/repository.py src/relationship_quest_chat/adapters/storage/in_memory.py tests/test_ordered_terminal_delivery_postgres.py tests/test_terminal_delivery_worker.py tests/test_fresh_migration_path.py
git commit -m "feat(delivery): serialize terminal events per user"
```

---

## Task 7: result delivery 재시도 정책을 무손실 정책으로 바꾼다

**Files:**

- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/src/relationship_quest_chat/adapters/outbound/api_svc.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/src/relationship_quest_chat/ports/terminal_delivery_repository.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/src/relationship_quest_chat/terminal_delivery_worker/loop.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/src/relationship_quest_chat/operations/events.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/tests/test_terminal_delivery_worker.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/tests/test_operational_events.py`

**Parallelization:**

- Lane: CHAT.
- Depends on: Task 6 commit.
- Consumes: Task 6의 retry/dead-letter repository methods.
- Produces: `TerminalDeliveryOutcome.APPLIED|OBSOLETE`, error `code`, unlimited transient
  retry, 5분 unknown-turn grace, 60초 capped backoff와 30초 주기 queue snapshot event.
- Unblocks: Task 8.

- [ ] **Step 1: 성공 결과 분류와 무한 retry 테스트를 작성한다**

`tests/test_terminal_delivery_worker.py`에 다음 세 사례를 추가한다.

- api-svc가 `{"outcome":"obsolete"}`를 반환하면 outbox row가 `DONE`이 된다.
- attempts가 10,000인 row도 HTTP 503이면 `PENDING`과 다음 retry 시각을 기록한다.
- 생성 후 1분인 row의 404 `UNKNOWN_TURN`은 `PENDING`, 생성 후 6분인 row의 같은
  오류는 `DEAD`가 된다.

401/403/409 identity conflict/400/422는 즉시 `DEAD`, 429/5xx/timeout은 `PENDING`이라는 table-driven test를 추가한다.
`test_queue_snapshot_is_emitted_at_most_once_per_30_seconds`는 두 번 연속 `run_once`를
호출해 snapshot event가 한 번만 나오고, monotonic clock을 30초 진행한 뒤 두 번째 event가
나오는지 검증한다.

- [ ] **Step 2: 현행 max-attempts 정책 때문에 실패하는지 확인한다**

Run:

```bash
cd /Users/johnhuh619/projects/relationship-quest-chat/.worktrees/ordered-delivery-chat
uv run pytest tests/test_terminal_delivery_worker.py tests/test_operational_events.py -q
```

Expected: retryable 오류가 `max_attempts` 뒤 FAILED로 끝나거나 response outcome을 읽지 않아 FAIL.

- [ ] **Step 3: delivery client가 응답 계약을 검증하게 한다**

```python
class TerminalDeliveryOutcome(StrEnum):
    APPLIED = "applied"
    OBSOLETE = "obsolete"


def deliver(self, job: TerminalDeliveryJob) -> TerminalDeliveryOutcome:
    payload_bytes = json.dumps(
        terminal_delivery_body(job),
        ensure_ascii=False,
    ).encode()
    request = Request(
        f"{self._base_url}{API_SVC_APPLY_TERMINAL.path}",
        data=payload_bytes,
        method=API_SVC_APPLY_TERMINAL.method,
    )
    with self._opener(request, timeout=self._timeout_seconds) as response:
        payload = json.loads(response.read())
    outcome = payload.get("outcome")
    if outcome in {"new", "replay"}:
        return TerminalDeliveryOutcome.APPLIED
    if outcome == "obsolete":
        return TerminalDeliveryOutcome.OBSOLETE
    raise ApiSvcHttpError(
        "unknown terminal delivery outcome",
        status_code=response.status_code,
        code="CONTRACT_VIOLATION",
        retryable=False,
    )
```

`terminal_delivery_body`에 outbox row의 사건 시각을 ISO-8601로 추가한다.

```python
"occurredAt": normalize_datetime(job.created_at).isoformat(),
```

HTTP 오류에는 `code`를 항상 부여한다. 404는 `UNKNOWN_TURN`, 409는 응답 detail의 code, 401/403은 `AUTHENTICATION_ERROR`, 400/422와 알 수 없는 2xx payload는 `CONTRACT_VIOLATION`을 사용한다.

- [ ] **Step 4: worker 정책을 retry/dead 결정으로 단순화한다**

`max_attempts` 분기를 제거한다. backoff는 capped exponential + jitter로 계산한다.

```python
delay = min(
    self._base_backoff_seconds * (2 ** min(job.attempts, 16))
    * self._jitter(0.8, 1.2),
    self._max_backoff_seconds,
)
```

분류 정책은 다음 코드 형태로 한 곳에 둔다.

```python
if error.code == "UNKNOWN_TURN":
    age = now - terminal_job_created_at(job)
    if age < timedelta(minutes=5):
        await retry(error, delay)
    else:
        await dead_letter(error)
elif error.retryable:
    await retry(error, delay)
else:
    await dead_letter(error)
```

`new`, `replay`, `obsolete`는 모두 fencing된 `complete_terminal_delivery_job`으로 `DONE` 처리한다. obsolete outcome은 별도 metric/log field로 남긴다.

`operations/events.py`의 기존 `terminal_delivery.*` event 이름을
`turn_result_delivery.queue`, `turn_result_delivery.delivered`,
`turn_result_delivery.retry`, `turn_result_delivery.dead_letter`,
`turn_result_delivery.lease_recovered`로 교체한다. `readyLanes`, `activeLanes`,
`oldestBlockedLaneSeconds` bounded field를 추가하고 기존 `pending`,
`oldestPendingSeconds`, `statusClass`, `latencyMs` field는 재사용한다.
`resolution` 허용값에는 `applied`, `obsolete`, `retry`, `dead_letter`를 추가한다.

worker는 monotonic clock 기준 30초에 한 번만
`terminal_delivery_queue_snapshot`을 조회해 `turn_result_delivery.queue`를 발행한다.
성공, obsolete, retry, dead-letter event에는 api-svc `statusClass`, 위 `resolution`과
bounded `latencyMs`를 포함한다.

- [ ] **Step 5: worker 테스트를 통과시킨다**

Run:

```bash
cd /Users/johnhuh619/projects/relationship-quest-chat/.worktrees/ordered-delivery-chat
uv run pytest tests/test_terminal_delivery_worker.py tests/test_operational_events.py -q
```

Expected: PASS. attempts가 커도 retryable 오류는 `DEAD`가 되지 않음.

- [ ] **Step 6: chat-svc 변경을 커밋한다**

```bash
cd /Users/johnhuh619/projects/relationship-quest-chat/.worktrees/ordered-delivery-chat
git add src/relationship_quest_chat/adapters/outbound/api_svc.py src/relationship_quest_chat/ports/terminal_delivery_repository.py src/relationship_quest_chat/terminal_delivery_worker/loop.py src/relationship_quest_chat/operations/events.py tests/test_terminal_delivery_worker.py tests/test_operational_events.py
git commit -m "fix(delivery): retry transient failures without loss"
```

---

## Task 8: worker 설정과 운영 이름을 책임에 맞게 분리한다

**Files:**

- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/src/relationship_quest_chat/config.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/src/relationship_quest_chat/adapters/outbound/catalog.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/src/relationship_quest_chat/terminal_delivery_worker/__main__.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/src/relationship_quest_chat/admin/canary_reset.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/pyproject.toml`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/deploy/roles.yaml`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/compose.yaml`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/compose.local.yaml`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/README.md`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/scripts/chat_compose_smoke.sh`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/docs/deployment/chat-svc-outbound-internal-api.md`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/docs/deployment/chat-svc-schema.md`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/docs/deployment/chat-svc-internal-api.md`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/docs/deployment/chat-svc-internal-api.html`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/docs/deployment/chat-svc-schema.html`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/docs/deployment/chat-svc-docker.md`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/docs/deployment/chat-svc-admin-content-api.md`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/docs/deployment/platform-api-chat-contract.md`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/docs/deployment/chat-svc-draft-streaming-client-qa.md`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/docs/deployment/release-evidence-handoff-20260825.md`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/docs/runbooks/chat-svc-deploy-rollback.md`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/docs/runbooks/character-chapter-uid-cutover.md`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/docs/runbooks/chat-db-backup-restore.md`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/docs/runbooks/local-admin-api.md`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/docs/runbooks/agent-character-onboarding.md`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/docs/runbooks/chat-svc-alerts.md`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/scripts/chat_restore_smoke.sh`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/CLAUDE.md`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/tests/test_terminal_delivery_worker.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/tests/test_restore_smoke_script.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/tests/test_canary_reset.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/tests/test_admin_deployment_contract.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/tests/test_chat_svc_compose_contract.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/tests/test_chat_svc_contract_docs.py`

**Parallelization:**

- Lane: CHAT.
- Depends on: Task 7 commit.
- Consumes: Task 7의 worker constructor와 retry policy.
- Produces: 새 console command, required deployment role, Compose service와 전용 설정.
- Unblocks: CHAT lane의 integration join.

- [ ] **Step 1: 전용 설정과 required role 계약 테스트를 작성한다**

`RuntimeSettings.from_env(mapping)`을 사용하는 test 세 개를 추가한다.

- `test_terminal_delivery_has_independent_concurrency_settings`는
  `RQC_TERMINAL_DELIVERY_MAX_IN_FLIGHT=4`와
  `RQC_TERMINAL_DELIVERY_MAX_BACKOFF_SECONDS=60`이 각각 parse되는지 검증한다.
- `test_terminal_delivery_requires_k_plus_two_database_connections`는 pool 4 + overflow 1,
  delivery concurrency 4에서 `SettingsError`가 발생하는지 검증한다.
- `test_terminal_delivery_lease_exceeds_api_timeout`는 lease 5초와 API timeout 10초에서
  `SettingsError`가 발생하는지 검증한다.

deployment role test는 `turn-result-delivery-worker`가 required이고 command가 새 executable인지 검증한다.
canary와 contract-doc test는 Alembic current head를
`0003_ordered_terminal_delivery`로 기대하는지 검증한다.
outbound catalog test는 `API_SVC_APPLY_TERMINAL.request_fields`에 `occurredAt`이 포함되고,
응답 outcome `new`, `replay`, `obsolete` 및 구조화된 409 conflict가 계약으로 기술되는지 검증한다.
Compose contract는 smoke script를 포함한 모든 실제 실행점이 새 service key만 사용하는지 검증한다.
schema/internal API 문서는 readiness current head를 `0003_ordered_terminal_delivery`로 고정하고,
outbound API 문서는 새 retry/dead-letter/obsolete 계약과 일치해야 한다.
restore smoke와 active 운영 문서/HTML/저장소 지침도 current head `0003`과 새 Compose
service key를 사용해야 한다. 과거 migration chain을 설명하는 `0002` 언급은 유지한다.
production topology는 `deploy/roles.yaml`의 inline generation과 7개 role/job을 따르되,
generation-worker 코드와 Compose service는 이번 계획에서 제거하지 않고 legacy rollback
compatibility로만 문서화한다.

- [ ] **Step 2: 현행 generation 설정 재사용 때문에 실패하는지 확인한다**

Run:

```bash
cd /Users/johnhuh619/projects/relationship-quest-chat/.worktrees/ordered-delivery-chat
uv run pytest tests/test_terminal_delivery_worker.py tests/test_admin_deployment_contract.py tests/test_chat_svc_compose_contract.py tests/test_chat_svc_contract_docs.py -q
```

Expected: 전용 설정과 role이 없어 FAIL.

- [ ] **Step 3: 전용 설정과 validation을 구현한다**

```python
terminal_delivery_max_in_flight: int = 4
terminal_delivery_max_backoff_seconds: float = 60.0
```

validation은 다음 불변식을 적용한다.

```python
if db_pool_size + db_max_overflow < terminal_delivery_max_in_flight + 2:
    raise SettingsError("terminal delivery requires K + 2 DB connections")
if worker_lease_seconds <= api_svc_timeout_seconds:
    raise SettingsError("terminal delivery lease must exceed API timeout")
```

`__main__.py`는 `generation_max_in_flight`와 `worker_max_attempts`를 더 이상 전달하지 않고 전용 concurrency/max-backoff를 전달한다.

`admin/canary_reset.py`의 `EXPECTED_MIGRATION_REVISION`과 관련 test/document contract의
head pin을 `0003_ordered_terminal_delivery`로 올린다. migration 자체나 다른 canary invariant는
변경하지 않는다.

`adapters/outbound/catalog.py`의 `API_SVC_APPLY_TERMINAL` 계약을 실제 worker client와 맞춘다.
request field에는 optional `occurredAt`을 넣고, 성공 body와 identity conflict가 더 이상
비계약 응답으로 기술되지 않도록 metadata/comment를 갱신한다.

`scripts/chat_compose_smoke.sh`와 deployment contract 문서의 실제 실행 service 이름도
`chat-turn-result-delivery-worker`로 바꾼다. outbound 문서는 unlimited transient retry,
5분 unknown-turn grace, 최종 60초 backoff, `obsolete` 성공과 구조화된 identity conflict를
기술한다. schema/internal API 문서의 current/readiness head는 `0003_ordered_terminal_delivery`다.
`scripts/chat_restore_smoke.sh`, Docker 문서, 생성된 active HTML, CLAUDE의 readiness 지침과
runbook의 현재 head/role 문구도 같은 값으로 맞춘다. 역사 설명의 `0002_free_chat`은
무차별 치환하지 않는다.
README와 active runbook은 운영 기본이 inline generation임을 명시하고 production rollout에서
generation-worker를 기동하지 않는다. 다만 별도 제거 계획 전까지 legacy rollback 절의
generation-worker executable/Compose 경로는 유지한다.
production-equivalent Compose smoke와 일반 로컬 기동 명령도 inline을 명시하고
generation-worker를 시작하지 않는다. Platform/client 계약은 inline disconnect가 pre-commit
generation을 취소하며 같은 `clientMessageId` 재시도가 필요할 수 있음을 설명한다.

- [ ] **Step 4: 새 executable alias와 배포 role을 추가한다**

rolling compatibility를 위해 이번 단계에서는 구형 script alias를 남기고, 모든 실제 실행 지점만 새 이름을 사용한다.

```toml
relationship-quest-turn-result-delivery-worker = "relationship_quest_chat.terminal_delivery_worker.__main__:main"
relationship-quest-terminal-delivery-worker = "relationship_quest_chat.terminal_delivery_worker.__main__:main"
```

`deploy/roles.yaml`에 다음 required role을 추가한다.

```yaml
- name: turn-result-delivery-worker
  command: ["relationship-quest-turn-result-delivery-worker"]
  check: ["relationship-quest-turn-result-delivery-worker", "--check"]
  stop_timeout: 90
  replace: drain
  required: true
```

assessment와 turn-result-delivery worker는 CD `.env` profile을 사용하지 않는다. runtime DSN,
내부 token, provider key와 역할별 설정은 infra export가 최소 권한으로 제공하며, API의
`chat-svc` profile을 worker task definition에 합치지 않는다.

claim fencing과 사용자별 partial unique index는 같은 코드 revision의 장애 복구를 보호하지만,
구형 global-batch claim SQL과 새 unique index의 혼합 배포까지 안전하게 만들지는 않는다.
초기 cutover와 이후 호환성이 확인되지 않은 revision 교체는 worker를 완전히 drain한 뒤 새
task를 기동한다. assessment-worker의 기존 drain 정책도 변경하지 않는다.

`compose.yaml` service도 `chat-turn-result-delivery-worker`와 새 command를 사용하고 전용 environment 값을 넣는다.
`compose.local.yaml`의 override service key도 같은 이름으로 맞춰 overlay가 실제 base service에 적용되게 한다.

- [ ] **Step 5: 설정과 배포 계약 테스트를 통과시킨다**

Run:

```bash
cd /Users/johnhuh619/projects/relationship-quest-chat/.worktrees/ordered-delivery-chat
uv run pytest tests/test_terminal_delivery_worker.py tests/test_admin_deployment_contract.py tests/test_chat_svc_compose_contract.py tests/test_chat_svc_contract_docs.py -q
docker compose config --quiet
```

Expected: PASS.

- [ ] **Step 6: chat-svc 변경을 커밋한다**

```bash
cd /Users/johnhuh619/projects/relationship-quest-chat/.worktrees/ordered-delivery-chat
git add CLAUDE.md src/relationship_quest_chat/config.py src/relationship_quest_chat/adapters/outbound/catalog.py src/relationship_quest_chat/terminal_delivery_worker/__main__.py src/relationship_quest_chat/admin/canary_reset.py pyproject.toml deploy/roles.yaml compose.yaml compose.local.yaml README.md scripts/chat_compose_smoke.sh scripts/chat_restore_smoke.sh docs/deployment/chat-svc-outbound-internal-api.md docs/deployment/chat-svc-schema.md docs/deployment/chat-svc-schema.html docs/deployment/chat-svc-internal-api.md docs/deployment/chat-svc-internal-api.html docs/deployment/chat-svc-docker.md docs/deployment/chat-svc-admin-content-api.md docs/deployment/platform-api-chat-contract.md docs/deployment/chat-svc-draft-streaming-client-qa.md docs/deployment/release-evidence-handoff-20260825.md docs/runbooks/chat-svc-deploy-rollback.md docs/runbooks/character-chapter-uid-cutover.md docs/runbooks/chat-db-backup-restore.md docs/runbooks/local-admin-api.md docs/runbooks/agent-character-onboarding.md docs/runbooks/chat-svc-alerts.md tests/test_terminal_delivery_worker.py tests/test_restore_smoke_script.py tests/test_canary_reset.py tests/test_admin_deployment_contract.py tests/test_chat_svc_compose_contract.py tests/test_chat_svc_contract_docs.py
git commit -m "feat(delivery): add turn result worker role"
```

---

## Task 9: ECS에 turn-result-delivery worker를 실제로 배치한다

**Files:**

- Modify: `/Users/johnhuh619/projects/infra/terraform/modules/chat-service/variables.tf`
- Modify: `/Users/johnhuh619/projects/infra/terraform/modules/chat-service/service.tf`
- Modify: `/Users/johnhuh619/projects/infra/terraform/modules/chat-service/outputs.tf`
- Modify: `/Users/johnhuh619/projects/infra/terraform/modules/api-server/variables.tf`
- Modify: `/Users/johnhuh619/projects/infra/terraform/modules/api-server/service.tf`
- Modify: `/Users/johnhuh619/projects/infra/terraform/envs/v1/20-platform/main.tf`
- Modify: `/Users/johnhuh619/projects/infra/terraform/envs/v1/20-platform/outputs.tf`
- Modify: `/Users/johnhuh619/projects/infra/terraform/envs/v2/20-platform/main.tf`
- Modify: `/Users/johnhuh619/projects/infra/terraform/envs/v2/20-platform/outputs.tf`
- Modify: `/Users/johnhuh619/projects/infra/terraform/README.md`
- Modify: `/Users/johnhuh619/projects/infra/tests/chat_worker_contract_test.sh`

**Parallelization:**

- Lane: INFRA.
- Depends on: I0 only.
- Consumes: fixed worker key/command, internal API DNS, concurrency and timeout values.
- Produces: `ecs_service_names["chat-turn-result-delivery"]`, private
  `api.${var.internal_zone_name}:8000`, and ECS worker service.
- Parallel with: API, CHAT and DEPLOY lanes.
- Forbidden files: application and deployments repositories.

- [ ] **Step 1: infra contract test를 presentation 대신 result delivery로 변경한다**

test는 v1/v2 stack 모두 다음을 검증한다.

```text
worker key: turn-result-delivery
command: relationship-quest-turn-result-delivery-worker
cpu: 256
memory: 512
RQC_TERMINAL_DELIVERY_MAX_IN_FLIGHT: 4
RQC_TERMINAL_DELIVERY_MAX_BACKOFF_SECONDS: 60
RQC_API_SVC_BASE_URL: http://api.${var.internal_zone_name}:8000
RQC_INTERNAL_AUTH_TOKEN: api-svc CHAT_SVC_INTERNAL_TOKEN과 같은 secret
```

`presentation` worker key와 `relationship-quest-presentation-worker` command가 없는지도 검증한다.

- [ ] **Step 2: contract test가 현행 stale worker를 잡는지 확인한다**

Run:

```bash
cd /Users/johnhuh619/projects/infra/.worktrees/ordered-delivery-infra
bash tests/chat_worker_contract_test.sh
```

Expected: 현행 `presentation` worker 때문에 FAIL.

- [ ] **Step 3: api-svc에 내부 Cloud Map 경로를 추가한다**

현재 api-server module은 public ALB routing만 사용하므로 worker가 사용할 내부 이름이 없다.
`terraform/modules/api-server/variables.tf`에 `vpc_cidr`, `discovery_namespace_id`,
`discovery_namespace_name`을 필수 입력으로 추가하고 base Fargate module에 다음 값을 넘긴다.

```hcl
discovery_enabled        = true
discovery_namespace_id   = var.discovery_namespace_id
discovery_namespace_name = var.discovery_namespace_name
discovery_name           = "api"
ingress_sg_ids            = [var.public_alb_sg_id]
ingress_cidrs             = [var.vpc_cidr]
```

v1/v2의 `module "api_server"` 호출에는 `local.vpc_cidr`와
`module.internal_routing.namespace_id/name`을 전달한다. public ALB 경로는 그대로 유지하고,
새 경로는 private DNS `api.${var.internal_zone_name}:8000`과 내부 token 인증을 사용한다.
chat-service와 api-server가 서로의 task security group output을 요구하는 Terraform cycle을
만들지 않기 위해 ingress는 VPC CIDR로 제한한다.

- [ ] **Step 4: module 문서와 output 의미를 일반 worker map으로 정정한다**

`variables.tf`, `service.tf`, `outputs.tf`의 assessment/presentation 한정 설명을 assessment/result-delivery 역할 설명으로 갱신한다. ECS service의 `for_each` 구조는 유지한다.

- [ ] **Step 5: v1/v2 stack의 worker map을 교체한다**

각 stack에서 `presentation` entry를 제거하고 다음 entry를 추가한다.

```hcl
turn-result-delivery = {
  command = "relationship-quest-turn-result-delivery-worker"
  cpu     = 256
  memory  = 512
  environment = {
    RQC_TERMINAL_DELIVERY_MAX_IN_FLIGHT       = "4"
    RQC_TERMINAL_DELIVERY_MAX_BACKOFF_SECONDS = "60"
    RQC_API_SVC_BASE_URL                      = "http://api.${var.internal_zone_name}:8000"
  }
}
```

새 public hostname이나 별도 load balancer를 만들지 않는다. 공통 worker secret map에 이미
있는 `RQC_INTERNAL_AUTH_TOKEN`은 api-svc의 `CHAT_SVC_INTERNAL_TOKEN`과 같은
`chat_parameter_arns["internal-token"]`을 사용하므로 그대로 유지한다.

Terraform은 worker ECS service를 `desired_count = 0`으로만 생성한다. steady-state replica
수 1의 정본은 deployments inventory이며, inventory sync와 manifest/digest/`--check` gate가
모두 통과한 뒤 `drain_and_start`가 처음으로 1까지 올린다. `_base`의
`ignore_changes = [task_definition, desired_count]`가 이후 infra apply에서 CD가 설정한 수를
되돌리지 않는다.

- [ ] **Step 6: Terraform format과 contract를 검증한다**

Run:

```bash
cd /Users/johnhuh619/projects/infra/.worktrees/ordered-delivery-infra
terraform fmt -check -recursive terraform
bash tests/chat_worker_contract_test.sh
```

Expected: PASS.

Run for each configured stack with credentials available:

```bash
cd /Users/johnhuh619/projects/infra/.worktrees/ordered-delivery-infra/terraform/envs/v1/20-platform
terraform validate
cd /Users/johnhuh619/projects/infra/.worktrees/ordered-delivery-infra/terraform/envs/v2/20-platform
terraform validate
```

Expected: PASS.

- [ ] **Step 7: infra 변경을 커밋한다**

```bash
cd /Users/johnhuh619/projects/infra/.worktrees/ordered-delivery-infra
git add terraform/modules/chat-service/variables.tf terraform/modules/chat-service/service.tf terraform/modules/chat-service/outputs.tf terraform/modules/api-server/variables.tf terraform/modules/api-server/service.tf terraform/envs/v1/20-platform/main.tf terraform/envs/v1/20-platform/outputs.tf terraform/envs/v2/20-platform/main.tf terraform/envs/v2/20-platform/outputs.tf terraform/README.md tests/chat_worker_contract_test.sh
git commit -m "feat(chat): provision turn result delivery worker"
```

---

## Task 10: deployment inventory를 실제 worker와 일치시킨다

**Files:**

- Modify: `/Users/johnhuh619/projects/deployments/environments/dev.yaml`
- Modify: `/Users/johnhuh619/projects/deployments/environments/prod.yaml`
- Modify: `/Users/johnhuh619/projects/deployments/scripts/sync-environment.sh`
- Modify: `/Users/johnhuh619/projects/deployments/tests/deploy_manifest_test.sh`
- Modify: `/Users/johnhuh619/projects/deployments/tests/render_test.sh`
- Modify: `/Users/johnhuh619/projects/deployments/tests/env_sync_test.sh`
- Create: `/Users/johnhuh619/projects/deployments/tests/fixtures/render/export-influencer-dev-chat-turn-result-delivery.json`
- Create: `/Users/johnhuh619/projects/deployments/tests/fixtures/render/golden-influencer-dev-chat-turn-result-delivery.json`
- Modify: `/Users/johnhuh619/projects/deployments/tests/fixtures/env_sync/outputs-platform.json`
- Modify: `/Users/johnhuh619/projects/deployments/tests/fixtures/env_sync/input-dev.yaml`
- Modify: `/Users/johnhuh619/projects/deployments/tests/fixtures/env_sync/golden-dev.yaml`

**Parallelization:**

- Lane: DEPLOY.
- Depends on: I0 only.
- Consumes: Terraform output key `chat-turn-result-delivery` and service role
  `turn-result-delivery-worker`.
- Produces: dev/prod role mapping, sync mapping and render golden contract.
- Parallel with: API, CHAT and INFRA lanes.
- Forbidden files: application and infra repositories.

- [ ] **Step 1: manifest contract를 새 role 이름으로 변경한다**

dev/prod 모두 다음 불변식을 검증한다.

```text
service role: turn-result-delivery-worker
dev ECS service: influencer-dev-chat-turn-result-delivery
prod ECS service: 빈 값 유지, prod infra apply 뒤 output으로 채움
presentation-worker role 없음
result delivery role 누락 시 render/deploy 실패
```

- [ ] **Step 2: 기존 manifest가 실패하는지 확인한다**

Run:

```bash
cd /Users/johnhuh619/projects/deployments/.worktrees/ordered-delivery-deployments
bash tests/deploy_manifest_test.sh
bash tests/render_test.sh
bash tests/env_sync_test.sh
```

Expected: 현행 `presentation-worker` mapping 또는 result delivery 누락 때문에 FAIL.

- [ ] **Step 3: environment와 sync mapping을 갱신한다**

두 environment의 chat-svc role mapping에서 `presentation-worker`를 제거하고
`turn-result-delivery-worker`를 추가한다. dev 값은
`influencer-dev-chat-turn-result-delivery`, 아직 infra가 없는 prod 값은 빈 문자열이다.
`sync-environment.sh`의 service path/key도 `chat-presentation`에서
`chat-turn-result-delivery`로 교체한다. env-sync fixture의 Terraform output key와 기대 YAML도
같이 변경한다.

golden manifest에는 chat-svc API, assessment-worker, turn-result-delivery-worker 세 역할이
정확히 나타나야 한다. 새 render input/golden pair는 family, container name, log group이
모두 `influencer-dev-chat-turn-result-delivery`이고 command가
`relationship-quest-turn-result-delivery-worker`, stop timeout이 90초인지 검증한다.

- [ ] **Step 4: deployment test를 통과시킨다**

Run:

```bash
cd /Users/johnhuh619/projects/deployments/.worktrees/ordered-delivery-deployments
bash tests/deploy_manifest_test.sh
bash tests/render_test.sh
bash tests/env_sync_test.sh
```

Expected: PASS.

- [ ] **Step 5: deployments 변경을 커밋한다**

```bash
cd /Users/johnhuh619/projects/deployments/.worktrees/ordered-delivery-deployments
git add environments/dev.yaml environments/prod.yaml scripts/sync-environment.sh tests
git commit -m "feat(chat): deploy turn result delivery role"
```

---

## Task 11: 교차 서비스 rollout과 장애 대응 절차를 고정한다

**Files:**

- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/docs/runbooks/chat-svc-deploy-rollback.md`
- Create: `/Users/johnhuh619/projects/api-svc/docs/chat-projection-delivery.md`

**Parallelization:**

- Lane: JOIN; coordinator only.
- Depends on: Tasks 2, 4, 5, 8, 9 and 10이 각 integration branch에 합류한 상태.
- Consumes: 네 repository의 최종 commit SHA와 test 결과.
- Produces: 검증된 rollout/rollback runbook.
- Parallel with: none.

- [ ] **Step 1: 두 서비스의 계약 검증 범위를 확인한다**

서로 다른 repository를 test import 경로로 결합하는 brittle한 통합 테스트는 만들지 않는다.
대신 각 서비스가 소유한 경계에서 다음 계약을 고정했는지 확인한다.

- chat-svc repository test: 사용자별 head claim, 다른 사용자 병렬 claim, retry head blocking,
  `DEAD` head unblocking, claim fencing.
- chat-svc worker/client test: HTTP 결과 분류, 무한 retry, 404 grace, `occurredAt` body.
- api-svc endpoint/persistence test: new/replay/obsolete/conflict, 멱등 history, 사건 시각,
  최신 포인터.
- api-svc route test: `(occurred_at, id)` 정렬과 compound cursor.

- [ ] **Step 2: API lane commit의 write set을 확인하고 합류시킨다**

작업자가 반환한 SHA를 coordinator shell의 `TASK_1_SHA`부터 `TASK_5_SHA`까지 환경
변수에 설정한다. 각 commit이 허용된 Files 목록만 수정했는지 확인한 뒤 API-JOIN
worktree에서 정해진 순서로 합류시킨다.

```bash
for commit_sha in "$TASK_1_SHA" "$TASK_2_SHA" "$TASK_3_SHA" "$TASK_4_SHA" "$TASK_5_SHA"; do
  git -C /Users/johnhuh619/projects/api-svc show --name-status --format= "$commit_sha"
done

git -C /Users/johnhuh619/projects/api-svc/.worktrees/api-integration cherry-pick "$TASK_1_SHA"
git -C /Users/johnhuh619/projects/api-svc/.worktrees/api-integration cherry-pick "$TASK_2_SHA"
git -C /Users/johnhuh619/projects/api-svc/.worktrees/api-integration cherry-pick "$TASK_3_SHA"
git -C /Users/johnhuh619/projects/api-svc/.worktrees/api-integration cherry-pick "$TASK_4_SHA"
git -C /Users/johnhuh619/projects/api-svc/.worktrees/api-integration cherry-pick "$TASK_5_SHA"
```

Expected: 예상 밖 파일이 없고 cherry-pick conflict가 발생하지 않음. conflict가 발생하면
coordinator가 임의 해결하지 않고 해당 작업자에게 branch 수정을 요청함.

- [ ] **Step 3: 네 저장소의 관련 regression suite를 실행한다**

Run:

```bash
cd /Users/johnhuh619/projects/api-svc/.worktrees/api-integration
uv run pytest tests/test_internal_chat_stream.py tests/test_chat_stream_persistence.py tests/routes/test_conversations_api.py tests/services/character_chat/test_send_message.py tests/services/character_chat/test_send_message_photo.py tests/migrations -q

cd /Users/johnhuh619/projects/relationship-quest-chat/.worktrees/ordered-delivery-chat
uv run pytest tests/test_terminal_delivery_worker.py tests/test_ordered_terminal_delivery_postgres.py tests/test_operational_events.py tests/test_fresh_migration_path.py -q

cd /Users/johnhuh619/projects/infra/.worktrees/ordered-delivery-infra
terraform fmt -check -recursive terraform
bash tests/chat_worker_contract_test.sh

cd /Users/johnhuh619/projects/deployments/.worktrees/ordered-delivery-deployments
bash tests/deploy_manifest_test.sh
bash tests/render_test.sh
bash tests/env_sync_test.sh
```

Expected: PASS.

- [ ] **Step 4: runbook에 배포 순서와 rollback 경계를 기록한다**

배포 순서는 반드시 다음과 같다.

```text
1. api-svc 052 migration 적용
2. api-svc 새 endpoint/projection 코드 배포
3. 새 chat-svc image build/push
4. 선언되지 않은 legacy terminal-delivery process가 실행 중이면 먼저 새 claim을 막고
   `RUNNING=0`까지 drain한 뒤, deployments의 기존 chat API ECS family/network를 빌려
   새 image로 chat-svc 0003 migration을 pre-infra RunTask one-shot으로 실행
5. 같은 새 digest를 chat_image_digest로 넘겨 infra apply; 내부 api DNS와 worker service 생성
6. deployments inventory sync
7. CI가 deployments manifest를 같은 digest와 현재 API/assessment/result-delivery 역할 계약으로
   교체했는지 확인한 뒤 세 역할을 같은 digest로 배포
8. outbox unresolved age와 queue snapshot, 배포 전후 DEAD 기준선, obsolete 수,
   delivery latency를 각각 확인
9. 안정화 후 stale presentation ECS service 제거 확인
```

rollback 시 DB migration은 application rollback 작업으로 내리지 않는다. api-svc `occurredAt`은 optional이고 chat-svc outbox constraint는 구형 `FAILED`를 허용하므로 구형 application image를 먼저 복귀할 수 있다. worker rollback 전에 새 claim을 막고 `RUNNING=0` 또는 명시적으로 승인한 만료 lease만 남은 안전 경계까지 drain하여 같은 ECS service의 신구 process가 동시에 claim하지 않게 한다. 복귀 뒤 invariant와 duplicate-history 검사를 다시 실행하고, 원인이 해결된 `DEAD` row만 replay한다.

운영 경보 기준도 기록한다.

```text
DEAD 증가: 즉시 경보
oldest unresolved age > 5분: 경보
같은 user RUNNING row > 1: DB invariant 위반, 즉시 경보
lease recovery 지속 증가: worker/API latency 조사
```

- [ ] **Step 5: runbook을 커밋한다**

```bash
cd /Users/johnhuh619/projects/relationship-quest-chat/.worktrees/ordered-delivery-chat
git add docs/runbooks/chat-svc-deploy-rollback.md
git commit -m "docs(delivery): document ordered worker rollout"

cd /Users/johnhuh619/projects/api-svc/.worktrees/api-integration
git add docs/chat-projection-delivery.md
git commit -m "docs(chat): document projection rollout"
```

---

## Task 12: 완료 기준을 증명한다

**Files:**

- Verify only; no source file changes expected

**Parallelization:**

- Lane: JOIN; coordinator only.
- Depends on: Task 11.
- Produces: repository별 자동 검증 결과와 staging 수동 검증 기록.
- Parallel with: none.

- [ ] **Step 1: 모든 저장소가 의도한 변경만 포함하는지 확인한다**

Run:

```bash
git -C /Users/johnhuh619/projects/relationship-quest-chat/.worktrees/ordered-delivery-chat status --short
git -C /Users/johnhuh619/projects/relationship-quest-chat/.worktrees/ordered-delivery-chat diff --check
git -C /Users/johnhuh619/projects/api-svc/.worktrees/api-integration status --short
git -C /Users/johnhuh619/projects/api-svc/.worktrees/api-integration diff --check
git -C /Users/johnhuh619/projects/infra/.worktrees/ordered-delivery-infra status --short
git -C /Users/johnhuh619/projects/infra/.worktrees/ordered-delivery-infra diff --check
git -C /Users/johnhuh619/projects/deployments/.worktrees/ordered-delivery-deployments status --short
git -C /Users/johnhuh619/projects/deployments/.worktrees/ordered-delivery-deployments diff --check
```

Expected: 관련 없는 사용자 변경은 그대로 보존되고, 새 변경에는 whitespace 오류가 없음.

- [ ] **Step 2: 최종 자동 검증을 실행한다**

Run:

```bash
cd /Users/johnhuh619/projects/api-svc/.worktrees/api-integration
uv run pytest tests/test_internal_chat_stream.py tests/test_chat_stream_persistence.py tests/routes/test_conversations_api.py tests/services/character_chat/test_send_message.py tests/services/character_chat/test_send_message_photo.py tests/migrations -q

cd /Users/johnhuh619/projects/relationship-quest-chat/.worktrees/ordered-delivery-chat
uv run pytest tests/test_terminal_delivery_worker.py tests/test_ordered_terminal_delivery_postgres.py tests/test_operational_events.py tests/test_fresh_migration_path.py -q

cd /Users/johnhuh619/projects/infra/.worktrees/ordered-delivery-infra
${TF_BIN:-terraform} fmt -check -recursive terraform
bash tests/chat_worker_contract_test.sh

cd /Users/johnhuh619/projects/deployments/.worktrees/ordered-delivery-deployments
PATH="/opt/homebrew/opt/gnu-sed/libexec/gnubin:$PATH" /opt/homebrew/bin/bash tests/deploy_manifest_test.sh
PATH="/opt/homebrew/opt/gnu-sed/libexec/gnubin:$PATH" /opt/homebrew/bin/bash tests/render_test.sh
PATH="/opt/homebrew/opt/gnu-sed/libexec/gnubin:$PATH" /opt/homebrew/bin/bash tests/env_sync_test.sh
```

macOS에서는 `TF_BIN=/opt/homebrew/bin/tofu`를 사용할 수 있다. deployments 검사는 associative
array와 GNU `sed -i`를 사용하므로 위 경로의 Bash 5/GNU sed가 필요하며, Linux CI에서는
기본 `bash`와 GNU sed를 사용한다. Expected: 모두 PASS.

- [ ] **Step 3: 실제 DB invariant를 확인한다**

staging migration 후 다음 query 결과가 0건인지 확인한다.

```sql
SELECT user_id, count(*)
FROM runtime.terminal_delivery_jobs
WHERE status = 'RUNNING'
GROUP BY user_id
HAVING count(*) > 1;
```

상태 집계는 감사 자료로 기록하되 queue snapshot의 상태별 집계로 간주하지 않는다.

```sql
SELECT status, count(*)
FROM runtime.terminal_delivery_jobs
GROUP BY status
ORDER BY status;

SELECT EXTRACT(EPOCH FROM (clock_timestamp() - MIN(created_at)))
       AS oldest_unresolved_age_seconds
FROM runtime.terminal_delivery_jobs
WHERE status IN ('PENDING', 'RUNNING', 'FAILED');

SELECT count(*) AS dead_count
FROM runtime.terminal_delivery_jobs
WHERE status = 'DEAD';
```

unresolved age만 queue의 oldest metric과 비교한다. `DEAD` 수는 배포 직전 baseline과
dead-letter event를 기준으로 비교하며 증가하면 staging을 중단한다.

- [ ] **Step 4: 수동 staging 시나리오를 확인한다**

동일 사용자가 빠르게 두 턴을 보내고 다른 사용자도 동시에 한 턴을 보낸다. api-svc task를 일시 중지했다가 복구한 뒤 다음을 확인한다.

- 다른 사용자 lane은 같은 worker concurrency에서 독립적으로 처리된다.
- 같은 사용자의 history는 실제 턴 순서를 유지한다.
- 각 logical turn의 `ChattingHistory`가 한 번만 생긴다.
- `last_chatting_id`는 논리적으로 가장 최신인 row를 가리킨다.
- outbox는 최종적으로 `DONE`이고 `DEAD`가 증가하지 않는다.

- [ ] **Step 5: 1차 범위 완료를 선언한다**

위 자동/수동 검증 증거를 기록한 뒤에만 ordered turn-result delivery를 완료로 간주한다. 다음 계획은 `generation-worker`와 구형 presentation/generation 상태 제거이며, 그 다음 계획은 client fallback retirement다.
