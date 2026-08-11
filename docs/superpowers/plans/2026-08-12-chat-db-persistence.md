# chat DB 영속화 (§5 스키마 + §11 1~3단계) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `PocRunStore`의 in-memory 상태를 스펙 §5 PostgreSQL 스키마로 영속화하고(§11 1단계),
`clientMessageId` 멱등·`X-User-Id` 소유자 검증(2단계), `assessment_jobs` outbox + `chat_worker`
폴링 워커(3단계)를 구현한다.

**Architecture:** 기존 hexagonal 패턴 그대로 — `ports/`에 `SplitRunRepository` Protocol,
`adapters/storage/`에 in-memory·PostgreSQL 두 adapter. 도메인·정산·`SplitChapterRuntime`은
**한 줄도 수정하지 않는다**(스펙 §11-7). 영속 표현은 lossless 직렬화 모듈(`split_serde`)이
소유하고, in-memory adapter도 **직렬화된 row 형태로 저장**해서 기본 테스트 스위트(도커 없이)가
serde 왕복을 전부 검증한다. PG adapter는 같은 serde를 쓰므로 PG 게이트 테스트는
SQL·트랜잭션·잠금만 검증하면 된다.

**Tech Stack:** SQLAlchemy 2.x **Core만**(ORM 금지) + psycopg 3 (sync) + Alembic.
코드베이스가 100% 동기식(FastAPI sync 핸들러 + threadpool)이므로 async 드라이버를 쓰지 않는다
— 스펙 결정 15(asyncio 주력)는 이후 단계다. 테스트용 PG는 `compose.yaml`의
`postgres:17-alpine`(호스트 포트 54329).

**정본 스펙:** `docs/superpowers/specs/2026-08-10-llm-service-production-architecture-design.md`
§5(DDL)·§6(워커·트랜잭션)·§11(승격 경로 1~3). DDL 원문은 스펙 §5(488~645행)를 그대로 따르고,
아래 "스펙 DDL과의 의도적 편차"만 다르다.

## Global Constraints

- 기준 커밋: `d891e6f` (main). 베이스라인: `uv run pytest -q` → **1010 passed**,
  `uv run ruff check .` → **기존 에러 1건**(`docs/character-authoring/modern-women-100-v1/validate_portfolio.py`
  I001 — 병행 세션 소유 파일이므로 **절대 수정 금지**, 새 에러 0개가 게이트).
- Python `>=3.12,<3.13`. ruff `line-length=100`, `select = ["E","F","I","UP","B"]`.
- 도메인(`domain/`)·`application/split_runtime.py`·정산 로직 수정 금지. versioned 자산
  (`data/personas`, `data/models`, `data/evaluation`, prompt) 수정 금지.
- `docs/character-authoring/` 이하 및 `apps/poc-web/`(프론트엔드) 수정 금지.
- §12 안건 4의 `turn_media` 테이블을 만들지 않는다. `dialogue_turns.emotion`은 컬럼만 만들고
  항상 NULL(§4.5, v2 발급 전).
- destructive git 금지. 커밋 메시지는 `.gitmessage` 템플릿(`<type>(<scope>): 요약` +
  `[왜]/[무엇을]/[영향]`, `Refs:` 생략).
- 워킹 브랜치: `feat/chat-db-persistence` (worktree에서 작업, main 직접 커밋 금지).
- 환경변수 이름: `RQC_DATABASE_URL`(예: `postgresql+psycopg://rqc:rqc@localhost:54329/rqc`),
  `RQC_ASSESSMENT_MODE`(`inline`|`enqueue`, 기본 `inline`).
- PG 게이트 테스트: pytest marker `pg`(pyproject에 등록). `RQC_DATABASE_URL` 미설정이면 skip.
  기본 `uv run pytest -q`는 도커 없이 전부 통과해야 한다.
- 테스트에서 실 provider 호출 금지(기존 규율 그대로) — stub pipeline만 사용.

## 현행 코드 사실 (리서치 확정, 2026-08-12)

구현자는 아래를 전제로 하되, 열어본 코드와 다르면 **멈추고 보고**한다.

- 영속 대상의 전부: `poc_api/service.py`의 `PocRunStore._runs: dict[str, RunRecord]`.
  `RunRecord` 필드 중 `pipeline`(live 객체)과 `persona`(resolved 객체)는 저장하지 않고
  `character_id`로 재구성한다(`PocPipelineFactory.persona_for/make`). `pending_assessment`/
  `pending_final`/`prev_axes`는 DB 모드에서 파생·소멸(태스크 5·7 참조).
- `SplitChapterSnapshot`(frozen dataclass, `application/split_runtime.py:103`)이 런타임 상태의
  전부다. `contract`(코드 생성)와 `assets`(`data/chapters/*.json`)는 `chapter_id`로 재파생.
- **재수화 요령**: `SplitChapterRuntime().start(run_id, contract=spec.contract_factory(),
  initial_state=spec.initial_state)`로 빈 스냅샷을 만든 뒤 `dataclasses.replace`로 저장된
  필드를 덮는다 — `template`/`contract`/`assets`가 생성 경로와 byte-동일해진다.
- `RelationshipState.recent_turn_reasons`(최근 5턴 reason frozenset 창)와 `version`은
  기존 어떤 serializer에도 없다. `state.version == assessed_through_turn` 불변이 성립한다
  (projector만 version을 올린다). `stage`는 run 중 불변(`with_scores`가 보존).
- `TurnAssessment`(`domain/assessment/models.py`): `impacts: tuple[ImpactProposal,...]`(≤3),
  `flag_candidates: frozenset[str]`, `blocker_candidates: frozenset[str]`,
  `topic_event_candidates: tuple[TopicEventCandidate,...]`, `meaningful: bool`,
  `schema_version = "turn-assessment-v1"`. `ImpactProposal` = (axis, direction, magnitude,
  reason_code, evidence — 모두 StrEnum/str). `TopicEventCandidate` = (activity, kind, actor,
  evidence, candidate_id|None).
- 중복 assessment 규칙(runtime이 소유, `split_runtime.py:297`): 동일 turn_no + 동등 객체 →
  no-op, 상이 → `SplitRuntimeViolation`. DB 계층은 이를 그대로 반영한다.
- `EvidenceLedger.append`는 contiguous turn_no·version 연속성을 강제한다. 빈 evidence 턴도
  record가 생긴다(applied_impacts가 0개여도 턴당 정확히 1 record).
- topic/objective ledger의 `processed_turns`는 projected 턴마다 전진 →
  `processed_turns == assessed_through_turn` 불변.
- 정산 판정은 재수화된 ledger **전체**를 다시 읽는다(judge가 len(records)·digest를 검사).
  따라서 직렬화는 **digest까지 byte-동일**해야 한다(라운드트립 후 `ledger.digest` 등가가 게이트).
- `chapter_spec(chapter_id)`(service.py가 import)와 `character_pins(character_id)`
  (`poc_api/generation.py`)가 contract/초기상태/버전 pin의 정본이다.
- 라우팅·베이트: `_route`는 `router_registry.router_for(contract.terminal_action)`,
  beat은 `contract.beats`의 `trigger_response_no == turn_no`에서 `resolve_beat`.
- 에러 매핑(app.py): `KeyError`→404 `RUN_NOT_FOUND`, `PermissionError`→409
  `CHAPTER_NOT_ACTIVE`, `PocGenerationFailure`→502 `GENERATION_FAILED`,
  `ValueError|RuntimeError`→400. 유지하고 새 코드(`FINAL_BARRIER_TIMEOUT` 503)만 추가한다.

## 스펙 §5 DDL과의 의도적 편차 (전부 여기 명시 — 그 외 편차 금지)

| # | 편차 | 이유 |
|---|---|---|
| D0 | 모든 id 컬럼은 `uuid`가 아니라 `text` (현행 `run_<hex12>`/`quest_<hex12>` 포맷 유지, 앱이 발급) | id 포맷 변경은 DTO·프론트·전체 테스트에 파급. uuid 전환은 별도 결정 |
| D1 | `relationship_events.kind` CHECK에 `'TURN'` 추가. 턴마다 seq=0 envelope 행(턴 레벨 필드 payload) + seq≥1 IMPACT/FLAG/BLOCKER 행 | evidence 0건 턴도 `TurnEvidenceRecord`가 존재 — envelope 없이는 contiguous 재구성 불가 |
| D2 | `topic_events`에 `payload jsonb NOT NULL` 추가 (actor·activity·kind·candidate_id·source_message_digest·rule_set_version) | 스펙 컬럼(event_type·evidence)만으로는 `TopicEventRecord` lossless 재구성 불가 |
| D3 | `settlements`에 `payload jsonb NOT NULL` 추가 (`FinalSettlementDecision` 전체 직렬형) | 스펙 컬럼에 metrics 블록·reason_codes·completion_action·target_stage·next_chapter_id가 없음 |
| D4 | `chapter_run_aggregate`에 `recent_turn_reasons jsonb NOT NULL DEFAULT '[]'` 추가 | novelty decay 입력. 파생(최근 5 record의 reason_codes)에 걸지 않고 저장 — rules 버전이 창 크기를 바꿔도 과거 run 재수화가 안전 |
| D5 | `dialogue_turns`에 `beat_id text`, `beat_candidate_id text` 추가 (`beat_variant`는 스펙 그대로) | `BeatResolution`(beat_id, variant, todays_activity) 재구성. candidate 객체는 assets에서 id로 복원 |
| D6 | `objective_events.payload`에 turn_no·rule_set_version·actor·act·activity·evidence·source_message_digest 저장, `event_type = f"{actor}/{act}:{activity}"` | 스펙 컬럼만으로는 record 재구성 불가. event_type 포맷은 `completion_events` 표기(`USER/PROPOSE:MUSICAL`)와 일치 |
| D7 | assessment_jobs claim은 `FOR UPDATE OF j SKIP LOCKED` (스펙 §6 주석의 verbatim SQL에서 한 토큰 이탈) | join된 chapter_runs 행 잠금이 같은 run의 모든 잡 claim을 막아 barrier drain 중 빈 배치 발생(liveness) — 잡 행 잠금은 유지되어 중복 전달 없음 |

`relationship_events` 컬럼 매핑(D1 상세): envelope(seq=0) `payload` =
`{"proposalDigest","ruleSetVersion","reasonCodes":[...정렬],"meaningful","positive",
"stateVersionBefore","stateVersionAfter"}`. IMPACT 행: `axis`/`delta`(applied)/`reason`
(reason_code)/`evidence` 컬럼 + `payload={"direction","requestedMagnitude",
"appliedMagnitude","noveltyBasisPoints"}`. FLAG/BLOCKER 행: `reason` 컬럼에 flag/blocker
이름, payload `{}`. 재구성은 envelope+event 행을 turn_no로 묶어 `TurnEvidenceRecord`로.

## File Structure

```
compose.yaml                                             # 신규: postgres:17-alpine (54329)
alembic.ini                                              # 신규
migrations/env.py, migrations/versions/0001_chat_schema.py   # 신규
src/relationship_quest_chat/ports/split_run_repository.py    # 신규: port + DTO + 에러
src/relationship_quest_chat/adapters/storage/split_serde.py  # 신규: lossless 직렬화
src/relationship_quest_chat/adapters/storage/split_in_memory.py      # 신규
src/relationship_quest_chat/adapters/storage/postgres/__init__.py    # 신규
src/relationship_quest_chat/adapters/storage/postgres/schema.py      # 신규: SQLAlchemy Core Table 정의
src/relationship_quest_chat/adapters/storage/postgres/repository.py  # 신규: PostgresSplitRunRepository
src/relationship_quest_chat/chat_worker/__init__.py      # 신규
src/relationship_quest_chat/chat_worker/loop.py          # 신규: AssessmentWorker
src/relationship_quest_chat/chat_worker/__main__.py      # 신규: 엔트리포인트
src/relationship_quest_chat/poc_api/service.py           # 수정: PocRunStore 포트 전환
src/relationship_quest_chat/poc_api/app.py               # 수정: 어댑터 선택 + X-User-Id
pyproject.toml                                           # 수정: deps + pg marker + 스크립트
tests/conftest.py                                        # 수정: pg 게이트 fixture
tests/test_split_serde.py                                # 신규
tests/test_split_run_repository_contract.py              # 신규: 두 adapter 공용 계약 스위트
tests/test_split_run_repository_postgres.py              # 신규: @pg — SQL·SKIP LOCKED·lease
tests/test_poc_store_persistence.py                      # 신규: 재기동 등가 golden
tests/test_poc_identity_idempotency.py                   # 신규: user_id + clientMessageId
tests/test_chat_worker.py                                # 신규: run_once·backoff·barrier
tests/test_chat_schema_migration.py                      # 신규: @pg — alembic upgrade 검증
```

---

### Task 1: 기반 — 의존성·compose·Alembic 스키마·스펙 상태줄 개정

**Files:**
- Modify: `pyproject.toml`
- Create: `compose.yaml`, `alembic.ini`, `migrations/env.py`, `migrations/versions/0001_chat_schema.py`
- Create: `src/relationship_quest_chat/adapters/storage/postgres/__init__.py`(빈 패키지),
  `src/relationship_quest_chat/adapters/storage/postgres/schema.py`
- Modify: `docs/superpowers/specs/2026-08-10-llm-service-production-architecture-design.md`(상태줄 1곳)
- Modify: `tests/conftest.py`
- Test: `tests/test_chat_schema_migration.py`

**Interfaces:**
- Produces: `schema.py`의 `metadata: sqlalchemy.MetaData`와 Table 객체
  `quest_sessions, chapter_runs, dialogue_turns, turn_assessments, relationship_events,
  topic_events, objective_events, chapter_run_aggregate, final_proposals, settlements,
  assessment_jobs` (이후 태스크 4가 import). conftest fixture `pg_engine`(marker `pg` 전용,
  `RQC_DATABASE_URL` 미설정 시 skip, 테스트마다 전 테이블 TRUNCATE).

- [ ] **Step 1: 의존성·marker 추가**

`pyproject.toml` dependencies에 `"sqlalchemy>=2.0.36,<3"`, `"psycopg[binary]>=3.2,<4"`,
`"alembic>=1.14,<2"` 추가. `[project.scripts]`에
`relationship-quest-chat-worker = "relationship_quest_chat.chat_worker.__main__:main"` 추가
(엔트리 모듈은 태스크 7에서 생성되므로 이 시점엔 스크립트 등록만).
`[tool.pytest.ini_options]`에 `markers = ["pg: requires a live PostgreSQL (RQC_DATABASE_URL)"]`
추가. `uv lock` 실행(`uv sync` 포함).

- [ ] **Step 2: compose.yaml 작성**

```yaml
services:
  postgres:
    image: postgres:17-alpine
    environment:
      POSTGRES_USER: rqc
      POSTGRES_PASSWORD: rqc
      POSTGRES_DB: rqc
    ports:
      - "54329:5432"
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U rqc -d rqc"]
      interval: 2s
      timeout: 2s
      retries: 15
```

- [ ] **Step 3: 실패하는 마이그레이션 테스트 작성** (`tests/test_chat_schema_migration.py`)

```python
import os

import pytest
import sqlalchemy as sa

pytestmark = pytest.mark.pg

EXPECTED_TABLES = {
    "quest_sessions", "chapter_runs", "dialogue_turns", "turn_assessments",
    "relationship_events", "topic_events", "objective_events",
    "chapter_run_aggregate", "final_proposals", "settlements", "assessment_jobs",
}


def test_migration_creates_all_tables(pg_engine):
    inspector = sa.inspect(pg_engine)
    assert EXPECTED_TABLES <= set(inspector.get_table_names())


def test_open_run_partial_unique_index_exists(pg_engine):
    inspector = sa.inspect(pg_engine)
    names = {ix["name"] for ix in inspector.get_indexes("chapter_runs")}
    assert "uq_chapter_runs_open" in names


def test_relationship_events_kind_check_includes_turn_envelope(pg_engine):
    with pg_engine.connect() as conn:
        row = conn.execute(sa.text(
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
            "WHERE conrelid = 'relationship_events'::regclass AND contype = 'c'"
        )).scalar_one()
    assert "TURN" in row
```

`tests/conftest.py`에 추가(기존 fixture는 건드리지 않는다):

```python
import os

import pytest


@pytest.fixture(scope="session")
def pg_engine():
    url = os.environ.get("RQC_DATABASE_URL")
    if not url:
        pytest.skip("RQC_DATABASE_URL is not set; start compose postgres to run pg tests")
    import sqlalchemy as sa
    from alembic import command
    from alembic.config import Config

    engine = sa.create_engine(url, future=True)
    try:
        with engine.connect():
            pass
    except Exception:  # noqa: BLE001 - unreachable DB must skip, not error
        pytest.skip("RQC_DATABASE_URL is set but unreachable")
    command.upgrade(Config("alembic.ini"), "head")
    yield engine
    engine.dispose()


@pytest.fixture()
def pg_clean(pg_engine):
    import sqlalchemy as sa

    from relationship_quest_chat.adapters.storage.postgres.schema import metadata

    with pg_engine.begin() as conn:
        tables = ", ".join(t.name for t in metadata.sorted_tables)
        conn.execute(sa.text(f"TRUNCATE {tables} CASCADE"))
    return pg_engine
```

- [ ] **Step 4: 실패 확인**

Run: `docker compose up -d postgres && RQC_DATABASE_URL=postgresql+psycopg://rqc:rqc@localhost:54329/rqc uv run pytest tests/test_chat_schema_migration.py -v`
Expected: FAIL (alembic.ini 없음 / 테이블 없음)

- [ ] **Step 5: schema.py + Alembic 구현**

`schema.py`: 스펙 §5 DDL(488~645행)을 SQLAlchemy Core `Table`로 옮긴다. 타입 매핑:
`uuid`→`sa.Text`(D0), `timestamptz`→`sa.TIMESTAMP(timezone=True), server_default=sa.text("now()")`,
`jsonb`→`sa.dialects.postgresql.JSONB`, 상태 CHECK는 `sa.CheckConstraint`. 편차 D1~D6 컬럼 포함.
partial unique index 2개는 `sa.Index(..., postgresql_where=sa.text("..."))`:
`uq_chapter_runs_open`(`status IN ('ACTIVE','RESOLVING')`), `uq_dialogue_turns_client_msg`
(`client_message_id IS NOT NULL`). `idx_assessment_jobs_sweep`도 스펙 그대로
(`postgresql_where=sa.text("status <> 'DONE'")`).
스펙과 컬럼·인덱스 이름을 글자 그대로 맞춘다(예: `assessed_through_turn`,
`lease_expires_at`, `carryover_from_run_id`).

`migrations/versions/0001_chat_schema.py`: `op.create_table` 손작성 대신
`from relationship_quest_chat.adapters.storage.postgres.schema import metadata` 후
`metadata.create_all(op.get_bind())` / downgrade는 `metadata.drop_all(op.get_bind())`.
(schema.py가 단일 정본 — DDL 이중화 금지.)

`migrations/env.py`: `RQC_DATABASE_URL` 환경변수를 읽어 `config.set_main_option("sqlalchemy.url", ...)`.
offline 모드는 지원하지 않아도 된다(`context.is_offline_mode()`면 RuntimeError).

- [ ] **Step 6: 통과 확인**

Run: `RQC_DATABASE_URL=... uv run pytest tests/test_chat_schema_migration.py -v`
Expected: 3 PASS. 이어서 `uv run pytest -q`(DB 게이트 밖 전체) → 1010 passed + 신규 3 skipped.

- [ ] **Step 7: 스펙 상태줄 개정**

`docs/superpowers/specs/2026-08-10-llm-service-production-architecture-design.md` 4행의
`- 상태: DRAFT — 팀 토론 자료 (§12 안건 합의 전까지 구현 착수 금지)` 를 다음으로 교체:

```
- 상태: DRAFT — 팀 토론 자료. 단, §5 스키마와 §11 1~3단계(영속화·멱등/소유자·outbox 워커)는
  chat-svc 내부 사항이라 §12 합의와 무관하게 착수 가능(2026-08-12 사용자 결정) — 구현 편차는
  `docs/superpowers/plans/2026-08-12-chat-db-persistence.md` "의도적 편차" 절이 정본.
  그 외 절(§4 계약·조합 모듈·스트리밍)은 합의 전 구현 착수 금지 유지.
```

- [ ] **Step 8: ruff + 커밋**

Run: `uv run ruff check .` → 기존 1건 외 새 에러 0.

```bash
git add pyproject.toml uv.lock compose.yaml alembic.ini migrations/ \
  src/relationship_quest_chat/adapters/storage/postgres/ tests/conftest.py \
  tests/test_chat_schema_migration.py \
  docs/superpowers/specs/2026-08-10-llm-service-production-architecture-design.md
git commit  # feat(storage): §5 chat 스키마 Alembic 마이그레이션과 pg 테스트 게이트
```

---

### Task 2: split_serde — 도메인 상태 lossless 직렬화

**Files:**
- Create: `src/relationship_quest_chat/adapters/storage/split_serde.py`
- Test: `tests/test_split_serde.py`

**Interfaces:**
- Consumes: 도메인 dataclass들(수정 없이 import만).
- Produces (태스크 3·4가 사용):

```python
@dataclass(frozen=True, slots=True)
class RunRows:
    """테이블 행 모양의 순수 dict 묶음. 키는 DB 컬럼명(snake_case)과 일치."""
    dialogue_turns: tuple[dict, ...]        # route NORMAL/FINAL 모두, beat 컬럼 포함
    turn_assessments: tuple[dict, ...]      # {"turn_no", "payload"}  (assessor_version은 adapter가 채움)
    relationship_events: tuple[dict, ...]   # D1 규약(envelope+event 행)
    topic_events: tuple[dict, ...]
    objective_events: tuple[dict, ...]
    aggregate: dict                         # axes·meaningful_count·distinct_positive_reasons·flags·blockers·assessed_through_turn·recent_turn_reasons
    final_proposal: dict | None
    settlement: dict | None                 # 평탄 컬럼 + payload(전체 직렬형)
    run_fields: dict                        # {"status","current_turn_no","assessed_through_turn"}

def snapshot_to_rows(snapshot: SplitChapterSnapshot) -> RunRows: ...
def snapshot_from_rows(*, run_id: str, chapter_id: str, rows: RunRows) -> SplitChapterSnapshot: ...
def turn_assessment_to_payload(assessment: TurnAssessment) -> dict: ...
def turn_assessment_from_payload(payload: dict) -> TurnAssessment: ...
```

  `snapshot_from_rows`는 내부에서 `chapter_spec(chapter_id)`로 빈 스냅샷을 만들고
  (`SplitChapterRuntime().start(...)` — "재수화 요령" 참조) `dataclasses.replace`로 덮는다.
  frozenset은 정렬 list로 직렬화, StrEnum은 `.value`, 복원은 enum 생성자.
  `completion_events` 재현 규칙: 저장된 `run_fields["status"]`가 COMPLETED이고 settlement의
  `final_character_dialogue`가 존재하면 `contract.completion_events`, 아니면 `()` —
  이 규칙은 Step 3의 시나리오 테스트가 실제 runtime 산출과 등가임을 고정한다.

- [ ] **Step 1: 실패하는 라운드트립 테스트 작성** (`tests/test_split_serde.py`)

시나리오 빌더로 실제 runtime을 구동해 스냅샷을 만든다(도메인 수정 없음, 기존 conftest의
`impact()` 헬퍼 재사용). 최소 6개 시나리오: ① turn 2개+assessment 완료(ACTIVE),
② assessment 미도착 pending(assessed_through < turns), ③ ch2 beat 해석 포함(WITH_SELECTION),
④ proposal→settle(RESOLVING, PASS 판정), ⑤ complete까지(COMPLETED, objective events 포함),
⑥ 15턴 무제안 HOLD(COMPLETED, proposal 없음). 각 시나리오에 대해:

```python
def assert_roundtrip(snapshot):
    rows = snapshot_to_rows(snapshot)
    rebuilt = snapshot_from_rows(run_id=snapshot.run_id,
                                 chapter_id=snapshot.contract.chapter_id, rows=rows)
    assert rebuilt == snapshot                       # frozen dataclass 깊은 등가
    assert rebuilt.evidence_ledger.digest == snapshot.evidence_ledger.digest
    assert rebuilt.topic_ledger.digest == snapshot.topic_ledger.digest
    assert rebuilt.objective_ledger.digest == snapshot.objective_ledger.digest
    assert snapshot_to_rows(rebuilt) == rows         # 고정점(fixpoint)
```

주의: `contract.chapter_id` 속성명이 다르면(예: `chapter_id`가 contract가 아니라 template에
있으면) 실제 코드를 읽고 맞춘다. `==` 등가가 contract/assets의 비값(non-value) 필드 때문에
실패하면 필드별 비교로 낮추되 **어느 필드가 왜 등가 불가인지 테스트 주석으로 남긴다**.
추가 단위 테스트: `turn_assessment_to_payload`→`from_payload` 등가, 빈 evidence 턴
(impacts 0개)의 envelope-only 왕복, `recent_turn_reasons` 창(5턴 초과 시나리오에서 절단 확인).

- [ ] **Step 2: 실패 확인** — `uv run pytest tests/test_split_serde.py -v` → import 에러 FAIL
- [ ] **Step 3: split_serde.py 구현** — "편차" 절의 컬럼 매핑 표를 그대로 코드로. json 직렬
  가능성(순수 str/int/bool/list/dict만)을 `json.dumps` 왕복으로 각 payload에서 확인.
- [ ] **Step 4: 통과 확인** — `uv run pytest tests/test_split_serde.py -v` 전부 PASS
- [ ] **Step 5: 전체 회귀 + ruff** — `uv run pytest -q` 1010+신규 PASS / `uv run ruff check .` 새 에러 0
- [ ] **Step 6: 커밋** — `feat(storage): split 스냅샷 lossless 직렬화 계층`

---

### Task 3: SplitRunRepository 포트 + in-memory adapter + 공용 계약 테스트

**Files:**
- Create: `src/relationship_quest_chat/ports/split_run_repository.py`
- Create: `src/relationship_quest_chat/adapters/storage/split_in_memory.py`
- Modify: `src/relationship_quest_chat/adapters/storage/__init__.py`(re-export 추가)
- Test: `tests/test_split_run_repository_contract.py`

**Interfaces:**
- Consumes: Task 2의 `RunRows`/`snapshot_to_rows`/`snapshot_from_rows`/`turn_assessment_to_payload`.
- Produces (태스크 4·5·6·7이 사용) — 포트 전문:

```python
"""Persistence port for split chapter runs (spec §5/§6).

Transaction boundaries mirror spec §6: each method is one atomic unit.
Adapters own the mapping; domain objects never learn about rows.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Protocol

from relationship_quest_chat.application.split_runtime import SplitChapterSnapshot


class SplitRepositoryError(RuntimeError):
    """Base class for persistence failures."""


class UnknownRun(SplitRepositoryError):
    """run_id does not exist (or is not owned by the requesting user)."""


class ConcurrentRunUpdate(SplitRepositoryError):
    """chapter_runs.state_version or aggregate.assessed_through_turn CAS failed."""


class ConflictingAssessment(SplitRepositoryError):
    """Same (run_id, turn_no, assessor_version) with a different payload."""


class OpenRunExists(SplitRepositoryError):
    """The quest session already has an ACTIVE/RESOLVING run (partial unique index)."""


@dataclass(frozen=True, slots=True)
class NewRun:
    run_id: str
    user_id: str
    quest_session_id: str
    new_quest_session: bool          # True → quest_sessions row도 INSERT
    character_id: str
    chapter_id: str
    meeting_context: str | None
    carryover_from_run_id: str | None
    persona_revision: str
    prompt_versions: Mapping[str, Mapping[str, str]]   # role → {"version": ..., "hash": ...}
    model_configs: Mapping[str, str]                   # role → model config id


@dataclass(frozen=True, slots=True)
class PersistedRun:
    run_id: str
    user_id: str
    quest_session_id: str
    character_id: str
    chapter_id: str
    meeting_context: str | None
    carryover_from_run_id: str | None
    state_version: int               # chapter_runs 낙관 잠금 카운터
    assessor_version: str            # 이 run의 assessment pin (prompt_versions["assessor"]["version"])
    snapshot: SplitChapterSnapshot


@dataclass(frozen=True, slots=True)
class AssessmentJob:
    run_id: str
    turn_no: int
    attempts: int


class SplitRunRepository(Protocol):
    # --- 생성·조회 ---
    def create_run(self, new_run: NewRun, *, initial_snapshot: SplitChapterSnapshot) -> None: ...
    def load_run(self, run_id: str, *, user_id: str | None = None) -> PersistedRun: ...
    def list_runs(self, *, user_id: str, character_id: str) -> tuple[PersistedRun, ...]: ...
    def find_client_message_turn(self, run_id: str, client_message_id: str) -> int | None: ...

    # --- 상태 전이 (각각 원자 단위, before/after 스냅샷 차분을 adapter가 영속화) ---
    def commit_turn(self, run_id: str, *, expected_state_version: int,
                    before: SplitChapterSnapshot, after: SplitChapterSnapshot,
                    client_message_id: str | None,
                    enqueue_assessment: bool) -> int: ...
    def record_assessment(self, run_id: str, *, turn_no: int,
                          before: SplitChapterSnapshot,
                          after: SplitChapterSnapshot) -> None: ...
    def begin_final(self, run_id: str, *, expected_state_version: int,
                    before: SplitChapterSnapshot, after: SplitChapterSnapshot) -> int: ...
    def record_settlement(self, run_id: str, *, expected_state_version: int,
                          before: SplitChapterSnapshot, after: SplitChapterSnapshot) -> int: ...
    def record_completion(self, run_id: str, *, expected_state_version: int,
                          before: SplitChapterSnapshot, after: SplitChapterSnapshot) -> int: ...

    # --- assessment jobs (outbox) ---
    def claim_assessment_jobs(self, *, batch: int, lease_seconds: float) -> tuple[AssessmentJob, ...]: ...
    def complete_assessment_job(self, run_id: str, turn_no: int) -> None: ...
    def fail_assessment_job(self, run_id: str, turn_no: int, *, retry_delay_seconds: float | None) -> None: ...
    def recover_expired_leases(self) -> int: ...
    def pending_assessment_stats(self) -> tuple[int, float | None]: ...   # (건수, 최고 대기 초)
```

계약 의미 규정(두 adapter가 동일해야 함 — 계약 테스트가 고정):

1. `commit_turn`은 dialogue turn 추가 + run 필드 갱신 + (enqueue 시) PENDING 잡 등록을
   원자적으로 수행하고 새 `state_version`(=expected+1)을 반환. `expected_state_version`
   불일치 → `ConcurrentRunUpdate`, 커밋된 것 없음.
2. `record_assessment`는 `turn_assessments` UPSERT + 이벤트 3종 append + aggregate 갱신을
   원자 수행. CAS는 aggregate의 `assessed_through_turn == before.assessed_through_turn`.
   동일 (turn_no, assessor_version)에 byte-동일 payload 재도착 → 조용히 no-op(잡만 DONE 가능),
   상이 payload → `ConflictingAssessment`. `state_version`은 건드리지 않는다(워커와 턴 경로의
   잠금 분리 — 스펙 §5 주석).
3. `load_run(user_id=...)`: 소유자 불일치는 존재 은닉 — `UnknownRun`(404 의미).
4. `create_run`: 같은 quest_session에 ACTIVE/RESOLVING run이 이미 있으면 `OpenRunExists`.
5. `claim_assessment_jobs`: PENDING이고 `next_retry_at <= now`인 잡을 `created_at` FIFO +
   **RESOLVING run 우선**으로 최대 batch개 RUNNING 전환(+lease). 반환된 잡은 다른 claim에
   보이지 않는다. `fail_assessment_job(retry_delay_seconds=None)` → FAILED 확정.
6. `recover_expired_leases`: lease 만료 RUNNING → PENDING, 되돌린 수 반환.

- [ ] **Step 1: 실패하는 계약 테스트 작성** (`tests/test_split_run_repository_contract.py`)

adapter 매개화 구조로 작성 — 태스크 4가 같은 스위트를 PG로도 돌린다:

```python
import pytest


@pytest.fixture(params=["memory"])
def repository(request):
    if request.param == "memory":
        from relationship_quest_chat.adapters.storage.split_in_memory import (
            InMemorySplitRunRepository,
        )
        return InMemorySplitRunRepository()
    raise AssertionError(request.param)
```

필수 케이스(각각 별도 테스트 함수, 시나리오 헬퍼는 test_split_serde의 빌더 재사용):
`create→load 왕복 스냅샷 등가`, `expected_state_version 불일치 ConcurrentRunUpdate`,
`OpenRunExists`(같은 계보 중복 생성), `record_assessment 멱등(no-op)/충돌(ConflictingAssessment)`,
`record_assessment CAS 충돌`, `load_run 소유자 불일치 UnknownRun`,
`find_client_message_turn 저장·조회`, `enqueue → claim FIFO → complete`,
`RESOLVING run 잡 우선 claim`, `fail→backoff 재claim / None→FAILED`,
`lease 만료 recover_expired_leases`, `pending_assessment_stats`.

- [ ] **Step 2: 실패 확인** — Run: `uv run pytest tests/test_split_run_repository_contract.py -v` → FAIL
- [ ] **Step 3: 포트 파일 작성** (위 전문 그대로) + `InMemorySplitRunRepository` 구현.
  내부 저장은 **직렬형 rows**(`snapshot_to_rows` 산출)와 메타 dict + `threading.RLock`.
  `load_run`은 항상 `snapshot_from_rows`로 재수화한다(살아있는 객체 캐시 금지 — 이것이 기본
  스위트가 serde를 관통하게 만드는 장치다). 시간은 `time.monotonic()`이 아니라
  `time.time()` 기반(잡 lease·retry가 wall clock 의미이므로) — 테스트 주입을 위해
  `clock: Callable[[], float] = time.time` 생성자 인자.
- [ ] **Step 4: 통과 확인** — 계약 스위트 전부 PASS
- [ ] **Step 5: 전체 회귀 + ruff** — `uv run pytest -q` / `uv run ruff check .` 새 에러 0
- [ ] **Step 6: 커밋** — `feat(storage): SplitRunRepository 포트와 in-memory adapter`

---

### Task 4: PostgresSplitRunRepository

**Files:**
- Create: `src/relationship_quest_chat/adapters/storage/postgres/repository.py`
- Modify: `tests/test_split_run_repository_contract.py`(params에 `"postgres"` 추가)
- Test: `tests/test_split_run_repository_postgres.py`

**Interfaces:**
- Consumes: Task 1 `schema.py`의 Table들, Task 2 serde, Task 3 포트.
- Produces: `PostgresSplitRunRepository(engine: sqlalchemy.Engine)` — 포트 전체 구현.
  `@classmethod from_environment(cls)` (`RQC_DATABASE_URL` 읽기, 없으면
  `SplitRepositoryError`) — 기존 `LangfuseSplitPromptGateway.from_environment` 패턴.

- [ ] **Step 1: 계약 스위트를 PG로 확장**

```python
@pytest.fixture(params=["memory", pytest.param("postgres", marks=pytest.mark.pg)])
def repository(request):
    if request.param == "memory":
        ...
    if request.param == "postgres":
        engine = request.getfixturevalue("pg_clean")
        from relationship_quest_chat.adapters.storage.postgres.repository import (
            PostgresSplitRunRepository,
        )
        return PostgresSplitRunRepository(engine)
```

- [ ] **Step 2: 실패 확인** — `RQC_DATABASE_URL=... uv run pytest tests/test_split_run_repository_contract.py -v` → postgres param 전부 FAIL
- [ ] **Step 3: 구현.** 규칙:
  - 트랜잭션 = `with self._engine.begin() as conn:` 메서드당 정확히 1개.
  - claim 쿼리는 스펙 §5 주석(633~641행)의 SQL을 SQLAlchemy `text()`로 그대로:
    `UPDATE ... WHERE (run_id, turn_no) IN (SELECT ... JOIN chapter_runs ... WHERE status='PENDING'
    AND (next_retry_at IS NULL OR next_retry_at <= now()) ORDER BY (r.status='RESOLVING') DESC,
    j.created_at LIMIT :batch FOR UPDATE SKIP LOCKED) RETURNING ...`.
  - `record_assessment`의 payload 비교는 저장된 jsonb를 파이썬 값으로 로드해 `==`
    (JSONB는 키 순서를 정규화하므로 dict 등가가 byte 등가를 대신한다 — 주석 명시).
  - CAS: `UPDATE chapter_runs SET state_version = state_version + 1, ... WHERE id=:run_id AND
    state_version=:expected` → `rowcount == 0`이면 `ConcurrentRunUpdate` raise 후 트랜잭션 롤백.
  - `IntegrityError`(uq_chapter_runs_open) → `OpenRunExists`로 변환.
- [ ] **Step 4: PG 전용 동시성 테스트** (`tests/test_split_run_repository_postgres.py`, `pytestmark = pytest.mark.pg`)

```python
def test_claim_skip_locked_no_double_delivery(pg_clean):
    """두 커넥션이 동시에 claim해도 같은 잡을 두 번 집지 않는다."""
    # repo 2개(같은 engine), 잡 6개 enqueue 후 ThreadPoolExecutor(2)로 동시 claim(batch=4)
    # → 두 결과의 (run_id, turn_no) 집합이 서로소이고 합집합 크기 == 6

def test_resolving_priority_orders_claim(pg_clean): ...
def test_lease_recovery_after_crash(pg_clean): ...   # RUNNING+과거 lease → recover → 재claim 가능
def test_concurrent_commit_turn_one_loser(pg_clean): ...  # 같은 run 동시 commit_turn → 한쪽 ConcurrentRunUpdate
```

- [ ] **Step 5: 통과 확인** — pg 포함 전 스위트 PASS, 기본 스위트(`uv run pytest -q`)는 skip으로 무영향
- [ ] **Step 6: ruff + 커밋** — `feat(storage): PostgreSQL split run repository`

---

### Task 5: PocRunStore 포트 전환 (인라인 assessment 유지)

**Files:**
- Modify: `src/relationship_quest_chat/poc_api/service.py`
- Modify: `src/relationship_quest_chat/poc_api/app.py`
- Test: `tests/test_poc_store_persistence.py`

**Interfaces:**
- Consumes: Task 3 포트·in-memory adapter, Task 4 PG adapter.
- Produces: `PocRunStore(pipeline_factory=..., repository: SplitRunRepository | None = None,
  assessment_mode: str = "inline")` — repository 미지정 시 내부에서
  `InMemorySplitRunRepository()` 생성(기존 테스트 무변경 통과의 핵심).
  `app.py`의 `_build_default_store()`가 `RQC_DATABASE_URL` 존재 시
  `PostgresSplitRunRepository.from_environment()`를 주입.

**설계 규칙:**
- `RunRecord`에서 `snapshot`·계보 필드가 repository로 이동한다. `pipeline`/`persona`는
  요청마다 `character_id`로 재구성하되 프로세스-로컬 캐시 dict
  `self._pipelines: dict[tuple[str, str, tuple[str, ...]], SplitModelPipeline]`
  (key: character_id, chapter_id, prior archive digests)로 재사용 — 살아있는 provider
  클라이언트는 영속 대상이 아니라 재구성 대상이다.
- `prev_axes`는 요청 스코프로 강등: DTO 직전에 "직전 assessed 턴까지의 axes"를
  evidence ledger에서 계산(마지막 record의 delta 합산을 빼는 방식이 아니라, 이번 요청
  처리 전 로드 시점의 `snapshot.state` axes를 잡아두는 현행 방식 유지 — 재기동 직후
  첫 응답의 deltas가 0이 되는 것은 허용, 테스트로 고정).
- `pending_assessment`(인라인 모드 재시도)는 유지하되 **프로세스-로컬 dict**
  `self._pending_assessments: dict[str, PendingAssessment]`로 이동(영속화 금지 — 스펙 §3
  "잃어버려도 되는 상태" 규율. 재기동으로 소실되면 해당 턴 assessment는 소실되는데,
  이것이 곧 태스크 7 outbox가 해소하는 결함 클래스임을 코드 주석으로 남긴다).
  `pending_final`은 파생으로 대체: 로드한 스냅샷이 `RESOLVING` + `settlement is not None`
  + `final_character_dialogue is None`이면 final 재시도 경로.
- version pin 기록: `create` 시 `NewRun.prompt_versions`/`model_configs`/`persona_revision`을
  `character_pins(character_id)`·`generation.py` 상수·`SplitPromptCompiler` 기본
  버전에서 채운다. `PersistedRun.assessor_version`이 태스크 7 워커의 turn_assessments
  pin이 된다.
- carryover: `_resolve_carryover`가 `self._runs` 대신 `repository.list_runs(...)`를 조회.
  `pass_archive`는 저장하지 않고 COMPLETED+PASS run의 재수화 스냅샷에서
  `build_successful_chapter_archive(snapshot, quest_session_id)`로 재구성.
  `prior_archives`는 `carryover_from_run_id` 체인을 따라가며 조상 run들을 재구성.
- 상태 전이 매핑(store 메서드 → 포트 호출): NORMAL 턴 성공 = `commit_turn(...,
  enqueue_assessment=(mode=="enqueue"))` 후 인라인 모드면 즉시 assess→`record_assessment`.
  final 경로 = `begin_final` → (barrier) → settle → `record_settlement` → 대사 생성 →
  `record_completion`. 15턴 무제안 = `commit_turn`(RESOLVING 전이 포함) → ... →
  `record_settlement`(COMPLETED).

- [ ] **Step 1: 실패하는 재기동 등가 테스트 작성** (`tests/test_poc_store_persistence.py`)

기존 `tests/test_poc_api_app.py`류의 Scripted stub factory 패턴을 재사용해 3개 테스트:

```python
def test_run_survives_store_restart(scripted_factory):
    """같은 backing repository 위에 store를 새로 만들어도 run이 이어진다."""
    repo = InMemorySplitRunRepository()
    store1 = PocRunStore(pipeline_factory=scripted_factory, repository=repo)
    created = store1.create(character_id="han-seoyun", chapter_id="FIRST_MEETING_CAFE")
    run_id = created["runId"]
    store1.send_message(run_id, "안녕하세요, 처음 뵙겠습니다.")
    store2 = PocRunStore(pipeline_factory=scripted_factory, repository=repo)  # ← 재기동
    dto = store2.get(run_id)
    assert dto["turn"]["used"] == 1
    assert dto["messages"] == store1.get(run_id)["messages"]
    store2.send_message(run_id, "주말엔 주로 뭐 하세요?")   # 이어서 진행 가능
    assert store2.get(run_id)["turn"]["used"] == 2

def test_full_pass_run_identical_with_and_without_restart(scripted_factory):
    """매 턴 store를 갈아끼워도 최종 settlement/digest가 단일 store 실행과 동일하다."""
    # 시나리오: preference 공개 → 긍정 4턴/2종 → proposal → PASS
    # run A: store 하나로 완주 / run B: 매 send_message마다 새 PocRunStore(같은 repo)
    # 비교: settlement dict 전체, unlockedChapterId, messages, debug.assessedThroughTurn

def test_carryover_after_restart(scripted_factory):
    """PASS 완주 후 재기동한 store에서 carryover_options·ch2 생성이 동작한다."""
```

- [ ] **Step 2: 실패 확인** — `uv run pytest tests/test_poc_store_persistence.py -v` → FAIL
- [ ] **Step 3: service.py 리팩터링** (위 설계 규칙대로). public API·DTO 모양·에러 매핑은
  불변 — 기존 `tests/test_poc_*` 전부가 무수정 통과해야 한다(수정이 필요해 보이면 멈추고
  근거 보고 — DTO 회귀는 리뷰 게이트다).
- [ ] **Step 4: app.py 배선** — `_build_default_store()`에서 `os.environ.get("RQC_DATABASE_URL")`
  존재 시 PG repository 주입 + `RQC_ASSESSMENT_MODE` 전달. 모듈 docstring의 `--reload` 경고를
  "DB 모드에서는 재기동 안전" 내용으로 갱신.
- [ ] **Step 5: 통과 확인** — 신규 3개 + 기존 전체: `uv run pytest -q` → 전부 PASS
- [ ] **Step 6: (pg) smoke** — `RQC_DATABASE_URL=... uv run pytest tests/test_poc_store_persistence.py tests/test_split_run_repository_contract.py -v` PASS
- [ ] **Step 7: ruff + 커밋** — `feat(poc): PocRunStore를 SplitRunRepository로 영속화`

---

### Task 6: X-User-Id 소유자 검증 + clientMessageId 멱등 (§11 2단계)

**Files:**
- Modify: `src/relationship_quest_chat/poc_api/app.py`, `src/relationship_quest_chat/poc_api/service.py`
- Test: `tests/test_poc_identity_idempotency.py`

**Interfaces:**
- Consumes: Task 3 포트의 `user_id` 파라미터·`find_client_message_turn`, Task 5의 store.
- Produces: `PocRunStore.create(..., user_id: str)`, `get(run_id, *, user_id)`,
  `send_message(run_id, user_message, *, user_id, client_message_id: str | None = None)`,
  `carryover_options(character_id, chapter_id, *, user_id)`.

**설계 규칙:**
- app.py에 헤더 추출 헬퍼: `def _user_id(x_user_id: str | None = Header(default=None)) -> str:
  return x_user_id or "local-dev-user"` — POC에는 게이트웨이가 없으므로 헤더 부재 시
  고정 기본값(스펙 §2의 "게이트웨이가 채운다" 전제의 로컬 대역). 다섯 핸들러 전부에 적용.
- 소유자 불일치는 `UnknownRun` → 기존 404 `RUN_NOT_FOUND` 매핑 그대로(존재 은닉).
- 멱등 규약(스펙 §4.1 146~148행): 같은 run에서 동일 `clientMessageId` 재요청은 **새 턴을
  만들지 않고 저장된 결과를 재반환**한다. 구현: `send_message` 진입부에서
  `find_client_message_turn(run_id, client_message_id)` 조회 → hit이면 provider 호출 없이
  해당 턴의 `characterDialogue`를 실은 DTO를 반환(`debug.route = "IDEMPOTENT_REPLAY"`).
  miss면 정상 진행하고 `commit_turn(client_message_id=...)`으로 저장.
  `clientMessageId`가 None이면 기존 동작 그대로(멱등 없음).
- FINAL 턴도 같은 규약(재요청 시 저장된 final DTO 재반환 — settlement는 이미 영속).

- [ ] **Step 1: 실패하는 테스트 작성** (`tests/test_poc_identity_idempotency.py`)

```python
def test_other_users_run_is_hidden(client_with_scripted_store):
    r = client.post("/v1/runs", json=..., headers={"X-User-Id": "user-a"})
    run_id = r.json()["runId"]
    assert client.get(f"/v1/runs/{run_id}", headers={"X-User-Id": "user-b"}).status_code == 404
    assert client.get(f"/v1/runs/{run_id}", headers={"X-User-Id": "user-a"}).status_code == 200

def test_duplicate_client_message_id_does_not_consume_a_turn(...):
    body = {"userMessage": "안녕하세요", "clientMessageId": "cmid-1"}
    first = client.post(url, json=body, headers=h).json()
    second = client.post(url, json=body, headers=h).json()
    assert second["turn"]["used"] == first["turn"]["used"] == 1
    assert second["characterDialogue"] == first["characterDialogue"]
    # scripted factory의 호출 횟수가 1턴분만 증가했는지도 고정(provider 재호출 없음)

def test_missing_header_defaults_to_local_dev_user(...): ...
def test_carryover_options_scoped_to_user(...): ...
```

- [ ] **Step 2: 실패 확인** → FAIL
- [ ] **Step 3: 구현** (설계 규칙대로 — service 시그니처 변경 + app 헤더 배선)
- [ ] **Step 4: 기존 테스트 회귀** — 기존 `tests/test_poc_*`는 user_id 인자 기본값이 없어
  깨질 수 있다. **테스트를 고치는 대신 호출부 하위호환을 유지한다**: store 메서드의
  `user_id`는 keyword-only + 기본값 `"local-dev-user"`. 그래도 깨지는 테스트가 있으면
  멈추고 목록 보고(리뷰 게이트).
- [ ] **Step 5: 통과 확인** — `uv run pytest -q` 전부 PASS
- [ ] **Step 6: ruff + 커밋** — `feat(poc): X-User-Id 소유 검증과 clientMessageId 멱등`

---

### Task 7: assessment outbox + chat_worker (§11 3단계)

**Files:**
- Create: `src/relationship_quest_chat/chat_worker/__init__.py`, `loop.py`, `__main__.py`
- Modify: `src/relationship_quest_chat/poc_api/service.py`(enqueue 모드 + barrier),
  `src/relationship_quest_chat/poc_api/generation.py`(assessment input 빌더 추출 시 필요한 최소만)
- Test: `tests/test_chat_worker.py`

**Interfaces:**
- Consumes: 포트의 job 메서드들, Task 5 store의 `assessment_mode`.
- Produces:

```python
# chat_worker/loop.py
@dataclass(frozen=True, slots=True)
class WorkerConfig:
    poll_interval_seconds: float = 0.5
    batch_size: int = 4
    lease_seconds: float = 120.0
    max_attempts: int = 3
    backoff_base_seconds: float = 2.0     # retry n → base * 2**(n-1)

class AssessmentWorker:
    def __init__(self, *, repository: SplitRunRepository,
                 pipeline_factory: PocPipelineFactory,
                 config: WorkerConfig = WorkerConfig(),
                 clock: Callable[[], float] = time.time) -> None: ...
    def run_once(self) -> int: ...        # sweep + claim + 처리, 처리한 잡 수 반환
    def run_forever(self, *, stop: threading.Event) -> None: ...
```

**설계 규칙:**
- `run_once`: ① `recover_expired_leases()` ② `claim_assessment_jobs(batch, lease)` ③ 잡마다:
  `load_run` → 대상 턴의 `AssessmentPromptInput`을 만들고(현재 service.py의 인라인 빌드
  로직을 `poc_api/service.py`의 module-level 함수 `build_assessment_prompt_input(...)`으로
  추출해 재사용 — 로직 복제 금지) → `pipeline.assess_turn` → runtime
  `submit_assessment`로 projector 적용 → `record_assessment` → `complete_assessment_job`.
- 실패 처리: `SplitOutputInvalidAfterRepair | AuthorClientError` → `attempts+1 >= max_attempts`
  면 `fail_assessment_job(retry_delay_seconds=None)`(FAILED — run은 barrier에서 멈춘다,
  스펙 §6 "조용한 오판정 없음"), 아니면 backoff 재시도. `ConflictingAssessment`는 즉시
  FAILED(멱등 키 충돌은 재시도 무의미). `ConcurrentRunUpdate`는 no-op 재큐(다른 워커가
  이미 반영).
- enqueue 모드의 `send_message`: 인라인 assess 블록을 건너뛰고 `commit_turn(...,
  enqueue_assessment=True)`만. DTO의 `reaction`은 생략되고 `relationship`은 마지막 assessed
  턴 기준이 된다(문서화 주석 + 테스트 고정). `pending_assessment` 재시도 경로는 enqueue
  모드에서 비활성(잡 테이블이 소유).
- final barrier(enqueue 모드): `_handle_final`에서 `begin_final` 후
  `assessed_through_turn == cutoff`이 될 때까지 repository를 poll(0.25s 간격, 기본 10s
  데드라인, 생성자 인자 `final_barrier_timeout_seconds`). 초과 시
  `PocFinalBarrierTimeout(RuntimeError)` raise → app.py에서 503
  `{"error": {"code": "FINAL_BARRIER_TIMEOUT", "retryable": true, "turnUnchanged": false}}`.
  재요청 시 RESOLVING + settlement None을 감지해 barrier부터 재개(현행 `_retry_final` 의미
  승격 — 스펙 §6 713~716행).
- `__main__.py`: `RQC_DATABASE_URL` 필수(없으면 종료 코드 2 + 안내), `GEMINI_API_KEY` 필수,
  `PostgresSplitRunRepository.from_environment()` + `default_role_clients()` 기반 factory,
  SIGTERM/SIGINT → `stop.set()` graceful. `--once` 플래그(argparse)로 `run_once` 1회 실행
  (스모크·운영 점검용).
- app.py 배선 가드: `RQC_ASSESSMENT_MODE=enqueue`인데 `RQC_DATABASE_URL`이 없으면 기동 시
  RuntimeError(인라인 fallback으로 조용히 강등하지 않는다).

- [ ] **Step 1: 실패하는 워커 테스트 작성** (`tests/test_chat_worker.py` — 전부 in-memory adapter + scripted stub, PG 불필요)

```python
def test_enqueue_mode_returns_before_assessment(...):
    # send_message 후 debug.assessedThroughTurn == 0, pending job 1건
def test_run_once_processes_job_and_projects(...):
    # worker.run_once() == 1 → assessedThroughTurn == 1, relationship 갱신
def test_out_of_order_jobs_project_contiguously(...):
    # 턴 1·2 enqueue, 잡 2를 먼저 처리해도(claim 순서 조작) projector가 1까지만/이후 2까지 반영
def test_failed_assessment_backoff_then_failed(...):
    # scripted assessor가 계속 실패 → attempts 소진 후 FAILED, stats에 잔존
def test_final_barrier_waits_then_settles(...):
    # 제안 직전 턴 잡을 아직 처리 안 함 → 별도 스레드에서 worker.run_once → barrier 통과, PASS
def test_final_barrier_timeout_maps_to_503(...):
    # 워커 없음 + timeout 0.5s → FINAL_BARRIER_TIMEOUT, run은 RESOLVING 유지, 재요청 성공
def test_worker_crash_lease_recovery(...):
    # claim 후 complete 없이 방치(주입 clock 전진) → recover → 다른 worker가 처리
```

- [ ] **Step 2: 실패 확인** → FAIL
- [ ] **Step 3: 구현** (설계 규칙 순서대로: input 빌더 추출 → worker → enqueue 모드 → barrier → 엔트리포인트)
- [ ] **Step 4: 통과 확인** — 신규 + `uv run pytest -q` 전체 PASS
- [ ] **Step 5: (pg) 종단 스모크** — pg 게이트 테스트 1개를 `tests/test_chat_worker.py`에 추가:
  PG repository + scripted stub으로 "턴 3개 enqueue → 워커 스레드 처리 → proposal → barrier →
  PASS completion"이 실제 SKIP LOCKED 경로로 완주. Run: `RQC_DATABASE_URL=... uv run pytest tests/test_chat_worker.py -v`
- [ ] **Step 6: ruff + 커밋** — `feat(worker): assessment outbox 폴링 워커와 final barrier`

---

### Task 8: 문서 정합 + 최종 검증

**Files:**
- Modify: `CLAUDE.md`(§1 13항, §8 P3, §5 핵심 파일 목록), `README.md`(실행 절 있으면 DB·워커 실행법 추가)
- Modify: `docs/superpowers/specs/2026-08-10-llm-service-production-architecture-design.md`
  (§11 1~3에 "(2026-08-12 구현: 편차는 계획 문서 참조)" 주석)
- Create: `docs/evaluations/chat-db-persistence-implementation-20260812.md`(작업일지 — 결정·편차·검증 수치)

- [ ] **Step 1: CLAUDE.md 갱신** — §1 13항의 "PostgreSQL … 아직 구현하지 않는다"에서 PostgreSQL 제거
  및 §8 P3를 "1~3단계 구현 완료(2026-08-12), 편차·정본은 계획 문서" 로 갱신. §5 목록에 신규
  핵심 파일(포트·serde·PG adapter·chat_worker) 추가.
- [ ] **Step 2: 작업일지 작성** — 베이스라인(1010)→최종 테스트 수, pg 게이트 수, 편차 D0~D6
  요약, 인라인 모드 잔존 이유(POC UI reaction 의존)와 제거 예정 시점(§11 5단계) 명시.
- [ ] **Step 3: 최종 게이트**

```bash
uv run ruff check .                       # 기존 1건 외 0
uv run pytest -q                          # 전부 PASS (도커 없이)
docker compose up -d postgres
RQC_DATABASE_URL=postgresql+psycopg://rqc:rqc@localhost:54329/rqc uv run pytest -q -m pg   # 전부 PASS
RQC_DATABASE_URL=... uv run alembic upgrade head   # idempotent 확인(재실행 no-op)
```

- [ ] **Step 4: 커밋** — `docs(persistence): DB 영속화 반영 문서 정합·작업일지`

---

## Self-Review 체크 결과 (계획 저작 시점)

1. **스펙 커버리지**: §11-1(Task 1~5), §11-2(Task 6), §11-3(Task 7), §5 DDL(Task 1, 편차
   D0~D6 명시), §6 트랜잭션·claim·lease·우선순위·barrier(Task 3·4·7), §4.1 멱등(Task 6),
   §2/§3 소유자·낙관 잠금(Task 3·4·6). **§11-3의 "인라인 호출 제거"는 부분 이행**:
   enqueue 모드가 스펙 경로이고 인라인은 POC 데모(reaction 즉시 표시) 보전용 기본값으로
   잔존 — 제거 시점은 조합 모듈 단계(§11-5). 이 스코프 판단은 최종 보고에 명시한다.
2. **타입 일관성**: 포트 시그니처(Task 3)와 소비처(Task 4·5·6·7) 대조 완료 —
   `find_client_message_turn`/`claim_assessment_jobs`/`record_assessment` 이름·인자 일치.
3. **재수화 리스크**: `contract`/`assets` 등가 실패 가능성은 Task 2 Step 1에 완화책
   (필드별 비교 + 주석) 명시. `completion_events` 파생 규칙은 시나리오 ⑤·⑥이 고정.
