# 공략도 진행도 Phase B 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** assessor를 writer와 병렬로 띄워 평가 시간이 대사 생성 뒤에 숨게 하고, 그 턴의 평가 결과를 `assessment_ready` 이벤트로 실어 Phase A가 만들어 둔 공략도와 카테고리 칩이 처음으로 사용자에게 도달하게 한다.

**Architecture:** 사용자 메시지가 admission을 통과하는 순간 `assessment_jobs`에 `PENDING_DIALOGUE` 잡을 만든다. 잡은 `client_message_id`로 키를 잡고, 입력에서 `characterDialogue`가 빠진다. 워커는 그 잡을 대사 생성과 동시에 집어 결과를 `assessment_results`에 미리 쓴다. 원장 적용은 `commit_turn`이 잡을 승격시킨 뒤에만 일어난다 — projection 커서가 커밋된 턴까지만 전진하기 때문에 "대사 커밋 없이 원장에 들어가지 않는다"는 불변식이 구조로 성립한다. 대사 생성이 영구 실패하면 잡은 `ORPHANED`가 되고 결과는 남아, 같은 `client_message_id` 재시도가 그것을 재사용한다.

**Tech Stack:** Python 3.12, PostgreSQL 16(alembic + raw SQL 트리거), SQLAlchemy Core, FastAPI SSE, pytest(`-m pg`), ruff.

**Spec:** [SDD 09](../../specs/09-affinity-progression-vocab-v3-parallel-assessor-sdd-v1.md) §7(`assessment_ready`)·§8 전체·§8.4·§9 영속화·§11 병렬 assessor 테스트·§12 Phase B 행. 설계 근거는 [2026-09-14 설계](../specs/2026-09-14-affinity-score-evidence-vocab-v3-design.md) §10.3. 선행 계획은 [Phase A](2026-09-15-affinity-progression-phase-a.md)이며 이 계획은 그 위에서만 의미가 있다.

## Repository Baseline

| 항목 | 값 |
|---|---|
| 저장소 | `/Users/johnhuh619/projects/relationship-quest-chat`, 브랜치 `codex/retire-session-head-shadow`, HEAD `6b921ad4`(Phase A Task 7까지 커밋 완료) |
| 비-pg 시험 실행기 | `uv run pytest -q -p no:cacheprovider`. 기준선 3,456 passed / 547 skipped / 3 failed(환경: `tests/capacity/test_reconciliation_fault.py` 2건 DB 가드, `tests/architecture/test_hexagonal_boundaries.py` 1건 로컬 venv의 eval 배포판). 이 3건은 이 계획의 대상이 아니다. |
| pg 레인 | 기본 스위트에 **들어 있지 않다**. 환경 변수로만 열린다: `RQC_PG_TEST_ADMIN_URL='postgresql+psycopg://dokilabs:dokilabs-local@127.0.0.1:54329/postgres' scripts/gate_postgres.sh`. 게이트는 `rqc_test_<random>` 일회용 DB를 만들어 `alembic upgrade head` → `content_release publish` → `verify` → `pytest -m pg`를 돌리고 DB를 지운다. **테스트 선택 인자를 받지 않고 약 8분 걸린다.** Phase A가 이 레인의 회귀를 놓친 이유가 이것이다. |
| pg 기준선 | 4 failed / 541 passed. 이 4건은 환경 기준선으로 받아들이고 이 계획의 대상이 아니다: `test_fresh_migration_path::test_head_schema_matches_metadata_and_reviewed_ddl`, `test_fresh_migration_path::test_ordered_terminal_delivery_migration_normalizes_legacy_rows_and_downgrades`, `test_run_events_postgres::test_full_backlog_rejects_new_admission_without_job_or_lease`, `test_turn_output_repository_contract::test_scoped_inline_recovery_preserves_other_runs_and_worker_attempts[postgres]`. **단, Task 1이 `test_head_schema_matches_metadata_and_reviewed_ddl`을 건드린다** — 마이그레이션이 스키마를 바꾸므로 이 테스트는 Task 1에서 통과 상태로 되돌려야 하고, 기준선 실패 4건은 3건이 된다. |
| pg 빠른 루프 | 8분짜리 게이트를 매 태스크마다 낼 수 없다. `tests/support/postgres.py`는 `current_database()`가 `rqc_test_[a-z0-9]+`와 정확히 일치하고 `RQC_PG_TEST_DATABASE`와 네 개의 자식 DSN(`RQC_DATABASE_URL`·`RQC_MIGRATION_DATABASE_URL`·`RQC_CONTENT_DATABASE_URL`·`RQC_ADMIN_DATABASE_URL`)이 모두 그 이름을 가리킬 때만 파괴적 테스트를 허용한다. 그 다섯을 손으로 맞추면 선택 실행이 된다(아래 명령). |
| 보정 원자료 | `outputs/assessor-context-mode-compare-20260914/results-flash-3-6-minimal.jsonl`·`results-flash-3-6-minimal-rest.jsonl`(scene 모드, 5세션 × 10턴). §8.4 실험은 같은 30쌍을 쓴다. |

### pg 빠른 루프(각 태스크가 이것으로 반복한다)

```bash
RQC_PHASE_B_DB="rqc_test_$(openssl rand -hex 6)"
RQC_PHASE_B_ADMIN="postgresql://dokilabs:dokilabs-local@127.0.0.1:54329/postgres"
psql "$RQC_PHASE_B_ADMIN" -c "CREATE DATABASE $RQC_PHASE_B_DB"
export RQC_PG_TEST_DATABASE="$RQC_PHASE_B_DB"
export RQC_DATABASE_URL="postgresql+psycopg://dokilabs:dokilabs-local@127.0.0.1:54329/$RQC_PHASE_B_DB"
export RQC_MIGRATION_DATABASE_URL="$RQC_DATABASE_URL"
export RQC_CONTENT_DATABASE_URL="$RQC_DATABASE_URL"
export RQC_ADMIN_DATABASE_URL="$RQC_DATABASE_URL"
uv run alembic upgrade head
uv run python -m scripts.db_ops.content_release publish
# 이제 선택 실행이 된다.
uv run pytest -q -m pg tests/integration/assessment/test_parallel_assessment_postgres.py
# 끝나면 지운다.
psql "$RQC_PHASE_B_ADMIN" -c "DROP DATABASE $RQC_PHASE_B_DB"
```

`RQC_PHASE_B_*`라는 이름은 일부러 골랐다 — `$HOME`·`$CODEX_HOME` 같은 시스템 변수를 재사용하지 않는다. 태스크를 닫기 전 한 번은 `scripts/gate_postgres.sh` 전체를 돌려 선택 실행이 가린 회귀가 없는지 확인한다.

## Global Constraints

- **커밋하지 않는 것**: `outputs/`·`_workspace/`·무관한 untracked 파일. 각 커밋은 그 태스크가 만진 파일만 stage한다. push·배포는 이 계획에 없다.
- 마이그레이션 번호는 **0022**다. SDD 09 §9는 `0015_parallel_assessment`라고 적었지만 `migrations/versions/0015_run_events.py`가 이미 그 번호를 쓰고 있고 현재 head는 `0021_generation_recovery_index`다. 스펙 정정으로 기록한다.
- 스키마를 바꾸는 태스크는 `uv run python -m tests.support.postgres_schema_snapshot --write`로 `tests/fixtures/postgres-schema.sql`을 재생성하고 그 diff를 커밋에 포함한다. diff를 눈으로 검토하지 않고 `--write`를 돌리는 것은 금지다 — 그 스냅샷이 CHECK·FK 동작·partial index 술어의 유일한 검토 지점이다.
- `EvidenceAppendBoundary`와 `project_assessment_results`의 커서 규칙(`assessed_through_turn + 1`부터 `len(dialogue_turns)`까지)은 바꾸지 않는다. §8.3의 두 불변식은 이 커서 위에서 성립해야 한다.
- 아카이브 계약(공략도를 저작하지 않은 챕터)과 자유 통화의 동작·digest는 바이트 불변이다. 자유 통화는 assessment 계약이 없어 잡을 만들지 않는다.
- 병렬 경로의 동시성·크래시 복구는 **실제 PostgreSQL 테스트로만** 고정한다. in-memory 어댑터는 계약 동등성(같은 메서드가 같은 값을 돌려준다)까지만 본다.
- wire가 바뀌는 태스크(Task 7의 frame 발행)만 `uv run python scripts/freeze_served_wire.py`를 돌린다. 나머지 태스크는 served-wire 해시를 바꾸면 안 된다.
- 각 태스크는 실패하는 테스트를 먼저 쓰고 통과시킨다(superpowers:test-driven-development).

---
## Task 1: 마이그레이션 0022 — 병렬 잡 상태·키·admission 회계

**Files:**
- Create: `migrations/sql/0022_parallel_assessment.sql`
- Create: `migrations/versions/0022_parallel_assessment.py`
- Modify: `src/relationship_quest_chat/adapters/storage/postgres/schema.py`(`assessment_jobs` 330–365, `assessment_results` 405–432)
- Modify: `tests/fixtures/postgres-schema.sql`(생성물, `--write`로만 갱신)
- Test: `tests/integration/assessment/test_parallel_assessment_migration.py`(신규, `pytestmark = pytest.mark.pg`)

**왜 컬럼 하나로 끝나지 않는가:** `assessment_jobs`의 CHECK 제약, `migrations/sql/0011_assessment_admission.sql`이 건 AFTER INSERT 트리거 `assessment_admission_transfer`, 그 트리거가 쓰는 admission 크레딧 회계, sweep 인덱스 `idx_assessment_jobs_sweep`이 모두 "잡이 생기는 시점 = 대사가 커밋된 시점"을 전제한다. 병렬화는 그 전제를 깬다. 특히 트리거는 잡이 INSERT되면 크레딧을 `RESERVED`(generation 소유)에서 `ASSESSMENT`(assessment 소유)로 옮기는데, 대사 커밋 전에 그렇게 되면 생성 실패 시 크레딧을 놓아주는 경로(`release_reason='generation_failed'`는 `state='RESERVED'`만 본다)가 동작하지 않아 admission 용량이 샌다. 같은 이유로 per-run 예산도 함께 무너진다: `0020_assessment_counters.sql`의 `assessment_run:<run_id>` 눈금은 크레딧이 `ASSESSMENT`일 때만 오르고 generation admission이 그 값이 3 이상이면 `ASSESSMENT_BACKLOG`로 거절하므로, 이전을 앞당기면 병렬화가 사용자의 다음 턴을 한 턴 일찍 막는다. 그래서 이 계획은 **상태가 아니라 `dialogue_committed_at`이라는 별도 컬럼을 크레딧 이전의 방아쇠로 삼는다** — 워커가 커밋 전 잡을 집어 `status`를 `RUNNING`으로 바꾸는 일과 대사가 커밋되는 일을 구분해야 하는데, 상태 한 칸으로는 그 둘이 구분되지 않기 때문이다.

**Interfaces (Produces):**
- `assessment_jobs.status` 허용값: `PENDING | PENDING_DIALOGUE | RUNNING | DONE | FAILED | ORPHANED`
- `assessment_jobs.client_message_id text NULL` — NULL은 레거시(커밋 시점 생성) 잡이다.
- `assessment_jobs.dialogue_committed_at timestamptz NULL` — `commit_turn`만 쓴다. 크레딧 이전의 유일한 방아쇠다.
- `assessment_results.client_message_id text NULL` — 어느 사용자 메시지의 평가인지 못 박는다.
- 부분 유니크 인덱스 `uq_assessment_jobs_client_message (run_id, client_message_id) WHERE client_message_id IS NOT NULL`
- sweep 인덱스 술어: `status NOT IN ('DONE','ORPHANED')`
- 트리거 `assessment_admission_transfer`: `AFTER INSERT OR UPDATE OF dialogue_committed_at`
- 트리거 `assessment_admission_orphan`: `AFTER UPDATE OF status ... WHEN (NEW.status = 'ORPHANED')`

**Steps:**

- [ ] **Step 1: 실패 테스트를 쓴다** — `tests/integration/assessment/test_parallel_assessment_migration.py`

```python
import pytest
import sqlalchemy as sa

pytestmark = pytest.mark.pg


def test_parallel_states_are_accepted(pg_engine, seeded_assessed_run):
    run_id, turn_no = seeded_assessed_run
    with pg_engine.begin() as conn:
        conn.execute(sa.text(
            "INSERT INTO runtime.assessment_jobs(run_id,turn_no,status,client_message_id)"
            " VALUES (:r,:t,'PENDING_DIALOGUE','cm-1')"
        ), {"r": run_id, "t": turn_no})
        status = conn.execute(sa.text(
            "SELECT status FROM runtime.assessment_jobs WHERE run_id=:r AND turn_no=:t"
        ), {"r": run_id, "t": turn_no}).scalar_one()
    assert status == "PENDING_DIALOGUE"


def test_pending_dialogue_insert_leaves_the_generation_credit_reserved(
    pg_engine, reserved_generation_credit
):
    """대사 커밋 전에는 크레딧이 generation 소유로 남는다(admission 누수 방지)."""
    run_id, turn_no = reserved_generation_credit
    with pg_engine.begin() as conn:
        conn.execute(sa.text(
            "INSERT INTO runtime.assessment_jobs(run_id,turn_no,status,client_message_id)"
            " VALUES (:r,:t,'PENDING_DIALOGUE','cm-1')"
        ), {"r": run_id, "t": turn_no})
        state = conn.execute(sa.text(
            "SELECT state FROM runtime.assessment_admission_credits"
            " WHERE run_id=:r AND turn_no=:t"
        ), {"r": run_id, "t": turn_no}).scalar_one()
    assert state == "RESERVED"


def test_dialogue_commit_marker_transfers_the_credit(pg_engine, reserved_generation_credit):
    run_id, turn_no = reserved_generation_credit
    with pg_engine.begin() as conn:
        conn.execute(sa.text(
            "INSERT INTO runtime.assessment_jobs(run_id,turn_no,status,client_message_id)"
            " VALUES (:r,:t,'PENDING_DIALOGUE','cm-1')"
        ), {"r": run_id, "t": turn_no})
        conn.execute(sa.text(
            "UPDATE runtime.assessment_jobs SET dialogue_committed_at=now(), status='PENDING'"
            " WHERE run_id=:r AND turn_no=:t"
        ), {"r": run_id, "t": turn_no})
        state = conn.execute(sa.text(
            "SELECT state FROM runtime.assessment_admission_credits"
            " WHERE run_id=:r AND turn_no=:t"
        ), {"r": run_id, "t": turn_no}).scalar_one()
    assert state == "ASSESSMENT"


def test_orphaned_job_releases_the_credit(pg_engine, reserved_generation_credit):
    run_id, turn_no = reserved_generation_credit
    with pg_engine.begin() as conn:
        conn.execute(sa.text(
            "INSERT INTO runtime.assessment_jobs(run_id,turn_no,status,client_message_id)"
            " VALUES (:r,:t,'PENDING_DIALOGUE','cm-1')"
        ), {"r": run_id, "t": turn_no})
        conn.execute(sa.text(
            "UPDATE runtime.assessment_jobs SET status='ORPHANED'"
            " WHERE run_id=:r AND turn_no=:t"
        ), {"r": run_id, "t": turn_no})
        row = conn.execute(sa.text(
            "SELECT state, release_reason FROM runtime.assessment_admission_credits"
            " WHERE run_id=:r AND turn_no=:t"
        ), {"r": run_id, "t": turn_no}).one()
    assert row.state == "RELEASED"
    assert row.release_reason == "assessment_orphaned"


def test_client_message_id_is_unique_per_run(pg_engine, two_turn_run):
    run_id = two_turn_run
    with pg_engine.begin() as conn:
        conn.execute(sa.text(
            "INSERT INTO runtime.assessment_jobs(run_id,turn_no,status,client_message_id)"
            " VALUES (:r,1,'PENDING_DIALOGUE','cm-1')"
        ), {"r": run_id})
    with pytest.raises(sa.exc.IntegrityError):  # noqa: PT012
        with pg_engine.begin() as conn:
            conn.execute(sa.text(
                "INSERT INTO runtime.assessment_jobs(run_id,turn_no,status,client_message_id)"
                " VALUES (:r,2,'PENDING_DIALOGUE','cm-1')"
            ), {"r": run_id})
```

픽스처 `pg_engine`은 기존 `tests/conftest.py`의 일회용 엔진을 그대로 쓴다. `seeded_assessed_run`·`reserved_generation_credit`·`two_turn_run`은 `tests/integration/assessment/test_admission_postgres.py`가 이미 쓰는 run 시드 헬퍼를 재사용하고, 없으면 그 파일의 시드 절차를 `tests/support/assessment_seed.py`로 추출해 두 파일이 같이 쓴다.

- [ ] **Step 2: 실패를 확인한다**

Run: pg 빠른 루프로 `uv run pytest -q -m pg tests/integration/assessment/test_parallel_assessment_migration.py`
Expected: FAIL — `new row for relation "assessment_jobs" violates check constraint "ck_assessment_jobs_status"`

- [ ] **Step 3: `migrations/sql/0022_parallel_assessment.sql`을 쓴다**

```sql
SET LOCAL lock_timeout = '5s';
LOCK TABLE runtime.assessment_jobs, runtime.assessment_results IN ACCESS EXCLUSIVE MODE;

ALTER TABLE runtime.assessment_jobs ADD COLUMN client_message_id text;
ALTER TABLE runtime.assessment_jobs ADD COLUMN dialogue_committed_at timestamptz;
ALTER TABLE runtime.assessment_results ADD COLUMN client_message_id text;

-- 기존 행은 모두 커밋된 턴의 잡이다. 그 사실을 데이터에 남겨야 트리거 조건이 과거와 같아진다.
UPDATE runtime.assessment_jobs SET dialogue_committed_at = created_at;

ALTER TABLE runtime.assessment_jobs DROP CONSTRAINT ck_assessment_jobs_status;
ALTER TABLE runtime.assessment_jobs ADD CONSTRAINT ck_assessment_jobs_status
  CHECK (status IN ('PENDING','PENDING_DIALOGUE','RUNNING','DONE','FAILED','ORPHANED'));

-- 커밋 전 잡은 turn_no만으로 식별할 수 없다. 재시도 재사용의 키가 client_message_id다.
ALTER TABLE runtime.assessment_jobs ADD CONSTRAINT ck_assessment_jobs_pending_dialogue_key
  CHECK (status <> 'PENDING_DIALOGUE' OR client_message_id IS NOT NULL);

CREATE UNIQUE INDEX uq_assessment_jobs_client_message
  ON runtime.assessment_jobs(run_id, client_message_id)
  WHERE client_message_id IS NOT NULL;

DROP INDEX runtime.idx_assessment_jobs_sweep;
CREATE INDEX idx_assessment_jobs_sweep
  ON runtime.assessment_jobs(status, next_retry_at)
  WHERE status NOT IN ('DONE','ORPHANED');

-- 크레딧 이전은 이제 "잡이 생겼다"가 아니라 "대사가 커밋됐다"에 달려 있다.
-- 본문은 0011이 아니라 0020_assessment_counters.sql이 마지막으로 갈아 끼운 판을 바탕으로
-- 한다. 0020이 크레딧 행 잠금 한 줄을 더했으므로 0011 본문을 베끼면 그 잠금이 사라진다.
CREATE OR REPLACE FUNCTION runtime.track_assessment_admission() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE r record;
BEGIN
  IF NEW.dialogue_committed_at IS NULL THEN RETURN NEW; END IF;
  SELECT runs.user_id,runs.status,runs.assessed_through_turn,
         jsonb_typeof(v.payload #> '{splitPromptBundle,assessment}')='object' AS assessed
  INTO r FROM runtime.chapter_runs runs
  JOIN runtime.run_content_snapshots pins ON pins.run_id=runs.id
  JOIN content.chapter_versions v ON v.id=pins.chapter_version_id
  WHERE runs.id=NEW.run_id FOR UPDATE OF runs;
  IF NOT FOUND OR NOT COALESCE(r.assessed,false) OR NEW.turn_no<=0
     OR r.status='ABANDONED' OR NEW.turn_no<=r.assessed_through_turn THEN RETURN NEW; END IF;
  PERFORM turn_no FROM runtime.assessment_admission_credits
   WHERE run_id=NEW.run_id AND turn_no=NEW.turn_no FOR UPDATE;
  PERFORM runtime.lock_assessment_admission_policy();
  INSERT INTO runtime.assessment_admission_credits(run_id,turn_no,user_id,reservation_id,state)
  VALUES(NEW.run_id,NEW.turn_no,r.user_id,'assessment:'||NEW.run_id||':'||NEW.turn_no,'ASSESSMENT')
  ON CONFLICT(run_id,turn_no) DO UPDATE SET state='ASSESSMENT',release_reason=NULL,
    updated_at=clock_timestamp();
  RETURN NEW;
END $$;

CREATE FUNCTION runtime.release_orphaned_assessment() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  PERFORM runtime.lock_assessment_admission_policy();
  UPDATE runtime.assessment_admission_credits
     SET state='RELEASED', release_reason='assessment_orphaned', updated_at=clock_timestamp()
   WHERE run_id=NEW.run_id AND turn_no=NEW.turn_no AND state<>'RELEASED';
  RETURN NEW;
END $$;

DROP TRIGGER assessment_admission_transfer ON runtime.assessment_jobs;
CREATE TRIGGER assessment_admission_transfer
  AFTER INSERT OR UPDATE OF dialogue_committed_at ON runtime.assessment_jobs
  FOR EACH ROW EXECUTE FUNCTION runtime.track_assessment_admission();
CREATE TRIGGER assessment_admission_orphan
  AFTER UPDATE OF status ON runtime.assessment_jobs
  FOR EACH ROW WHEN (NEW.status = 'ORPHANED')
  EXECUTE FUNCTION runtime.release_orphaned_assessment();
```

- [ ] **Step 4: `migrations/versions/0022_parallel_assessment.py`를 쓴다**(0011의 패턴 그대로)

```python
"""Parallel assessment job states, client message key, and admission accounting."""

from pathlib import Path

from alembic import op

revision = "0022_parallel_assessment"
down_revision = "0021_generation_recovery_index"
branch_labels = None
depends_on = None


def upgrade() -> None:
    sql = (Path(__file__).parents[1] / "sql" / "0022_parallel_assessment.sql").read_text()
    op.get_bind().exec_driver_sql(sql)


def downgrade() -> None:
    conn = op.get_bind()
    conn.exec_driver_sql("SET LOCAL lock_timeout = '5s'")
    conn.exec_driver_sql(
        "LOCK TABLE runtime.assessment_jobs, runtime.assessment_results "
        "IN ACCESS EXCLUSIVE MODE"
    )
    # 병렬 잡이 남아 있으면 되돌릴 수 없다. 먼저 배수하고 projection을 끝내라.
    if conn.exec_driver_sql(
        "SELECT count(*) FROM runtime.assessment_jobs "
        "WHERE status IN ('PENDING_DIALOGUE','ORPHANED')"
    ).scalar_one():
        raise RuntimeError("cannot drop parallel assessment while pre-commit jobs remain")
    conn.exec_driver_sql("""
      DROP TRIGGER assessment_admission_orphan ON runtime.assessment_jobs;
      DROP TRIGGER assessment_admission_transfer ON runtime.assessment_jobs;
      DROP FUNCTION runtime.release_orphaned_assessment();
      DROP INDEX runtime.uq_assessment_jobs_client_message;
      DROP INDEX runtime.idx_assessment_jobs_sweep;
      CREATE INDEX idx_assessment_jobs_sweep
        ON runtime.assessment_jobs(status, next_retry_at) WHERE status <> 'DONE';
      ALTER TABLE runtime.assessment_jobs
        DROP CONSTRAINT ck_assessment_jobs_pending_dialogue_key;
      ALTER TABLE runtime.assessment_jobs DROP CONSTRAINT ck_assessment_jobs_status;
      ALTER TABLE runtime.assessment_jobs ADD CONSTRAINT ck_assessment_jobs_status
        CHECK (status IN ('PENDING','RUNNING','DONE','FAILED'));
      ALTER TABLE runtime.assessment_jobs DROP COLUMN dialogue_committed_at;
      ALTER TABLE runtime.assessment_jobs DROP COLUMN client_message_id;
      ALTER TABLE runtime.assessment_results DROP COLUMN client_message_id;
      CREATE TRIGGER assessment_admission_transfer AFTER INSERT ON runtime.assessment_jobs
        FOR EACH ROW EXECUTE FUNCTION runtime.track_assessment_admission();
    """)
```

다운그레이드가 `track_assessment_admission()`을 되돌리는 `CREATE OR REPLACE` 블록도 같은 문자열에 넣는다. 되돌릴 대상은 **`migrations/sql/0020_assessment_counters.sql`에 있는 판**이다 — 0011이 아니다. 그 파일이 이 함수를 마지막으로 갈아 끼웠고, 0011 본문으로 되돌리면 0020이 더한 크레딧 행 잠금이 사라져 회계가 경쟁 상태에 놓인다.

- [ ] **Step 5: `schema.py`의 메타데이터를 마이그레이션과 일치시킨다**

`assessment_jobs`에 `sa.Column("client_message_id", sa.Text)`와 `sa.Column("dialogue_committed_at", sa.TIMESTAMP(timezone=True))`를 더하고, `CheckConstraint`의 문자열을 여섯 상태로 바꾸고, `ck_assessment_jobs_pending_dialogue_key` CheckConstraint와 `uq_assessment_jobs_client_message` 부분 유니크 인덱스를 더하고, `idx_assessment_jobs_sweep`의 `postgresql_where`를 `sa.text("status NOT IN ('DONE','ORPHANED')")`로 바꾼다. `assessment_results`에는 `sa.Column("client_message_id", sa.Text)`를 더한다.

- [ ] **Step 6: 마이그레이션과 메타데이터의 드리프트가 없는지 확인한다**

Run: `uv run pytest -q -m pg tests/adapters/storage/test_fresh_migration_path.py::test_head_schema_matches_metadata_and_reviewed_ddl`
Expected: DDL 스냅샷 불일치로 FAIL. autogenerate diff가 비어 있어야 하고(비어 있지 않으면 Step 5가 틀렸다), 실패 사유는 `tests/fixtures/postgres-schema.sql`뿐이어야 한다.

- [ ] **Step 7: DDL 스냅샷을 재생성하고 diff를 검토한다**

```bash
uv run python -m tests.support.postgres_schema_snapshot --write
git diff --stat tests/fixtures/postgres-schema.sql
```

diff에 나타나야 하는 것은 두 컬럼, 두 CHECK, 한 유니크 인덱스, sweep 술어, 두 트리거와 한 함수뿐이다. 다른 표가 움직였다면 Step 3의 SQL이 과했다는 뜻이다.

- [ ] **Step 8: 테스트를 통과시킨다**

Run: `uv run pytest -q -m pg tests/integration/assessment/test_parallel_assessment_migration.py tests/adapters/storage/test_fresh_migration_path.py`
Expected: PASS(기준선 실패 4건 중 `test_head_schema_...`가 빠져 3건이 된다)

- [ ] **Step 9: 커밋**

```bash
git add migrations/sql/0022_parallel_assessment.sql migrations/versions/0022_parallel_assessment.py \
  src/relationship_quest_chat/adapters/storage/postgres/schema.py \
  tests/fixtures/postgres-schema.sql tests/integration/assessment/test_parallel_assessment_migration.py
git commit -m "feat(assessment): 병렬 assessment 잡 상태와 admission 회계를 마이그레이션하라"
```

---
## Task 2: `AssessmentPromptInput.character_dialogue`를 선택으로 만든다

**Files:**
- Modify: `src/relationship_quest_chat/domain/prompting/split_inputs.py:86-101`(`AssessmentPromptInput`)
- Modify: `src/relationship_quest_chat/domain/prompting/split_assessment.py:100-110`(`current_pair` 직렬화)
- Modify: `src/relationship_quest_chat/application/assessment_fingerprint.py:40-45`
- Modify: `src/relationship_quest_chat/application/assessment_input.py`(새 빌더 추가)
- Test: `tests/domain/prompting/test_assessment_without_dialogue.py`(신규), `tests/application/test_assessment_fingerprint.py`

**Interfaces (Produces):**
- `AssessmentPromptInput.character_dialogue: str | None = None`. `None`이면 `[CURRENT_COMMITTED_TURN]` JSON에서 `characterDialogue` 키가 빠진다. 빈 문자열은 여전히 거부한다.
- `build_pending_assessment_prompt_input(snapshot: ChapterSnapshot, *, user_message: str, meeting_context: MeetingContext | None, prior_archives: tuple[ChapterDialogueArchive, ...] = ()) -> AssessmentPromptInput` — 아직 커밋되지 않은 턴의 입력을 만든다.
- `assessment_input_fingerprint`의 해시 재료는 그대로 두고 `characterDialogue`에 `None`이 들어간다. 커밋된 입력의 해시는 바이트 불변이다.

**Consumes:** 없음(Task 1과 독립이다).

**Steps:**

- [ ] **Step 1: 실패 테스트를 쓴다** — `tests/domain/prompting/test_assessment_without_dialogue.py`

```python
import json

import pytest

from relationship_quest_chat.domain.prompting.split import AssessmentPromptInput


def _input(**overrides):
    base = dict(
        chapter_key="FIRST_MEETING_CAFE",
        scene_key="CAFE_WINDOW_SEAT",
        meeting_context=None,
        history=(),
        current_user_message="오늘 커피 맛이 어때요?",
    )
    base.update(overrides)
    return AssessmentPromptInput(**base)


def test_character_dialogue_defaults_to_none():
    assert _input().character_dialogue is None


def test_blank_character_dialogue_is_still_rejected():
    with pytest.raises(ValueError, match="character dialogue"):
        _input(character_dialogue="   ")


def test_compiled_pair_omits_the_key_when_dialogue_is_absent(compiled_assessment_prompt):
    """병렬 호출에서는 이번 턴 캐릭터 대사가 아예 존재하지 않는다."""
    text = compiled_assessment_prompt(_input()).messages[-1].content
    payload = json.loads(text[text.index("{") : text.rindex("}") + 1])
    assert "characterDialogue" not in payload
    assert payload["userMessage"] == "오늘 커피 맛이 어때요?"


def test_compiled_pair_is_byte_identical_when_dialogue_is_present(compiled_assessment_prompt):
    """기존 커밋 경로의 wire는 한 바이트도 움직이면 안 된다."""
    with_dialogue = _input(character_dialogue="괜찮네요.")
    text = compiled_assessment_prompt(with_dialogue).messages[-1].content
    assert '"characterDialogue": "괜찮네요.", "userMessage"' in text
```

`compiled_assessment_prompt` 픽스처는 `tests/application/test_modular_split_prompting.py`가 쓰는 번들·프레임·페르소나 조립을 그대로 부르는 얇은 래퍼다. 그 파일에 이미 있으면 재사용하고, 없으면 `tests/support/prompting.py`로 추출한다.

- [ ] **Step 2: 실패를 확인한다**

Run: `uv run pytest -q tests/domain/prompting/test_assessment_without_dialogue.py`
Expected: FAIL — `TypeError: AssessmentPromptInput.__init__() missing 1 required positional argument: 'character_dialogue'`

- [ ] **Step 3: `split_inputs.py`를 고친다**

```python
@dataclass(frozen=True, slots=True)
class AssessmentPromptInput:
    chapter_key: str
    scene_key: str
    meeting_context: MeetingContext | None
    history: tuple[ChatMessage, ...]
    current_user_message: str
    # 병렬 assessor(SDD 09 §8.2)에서는 이번 턴 캐릭터 대사가 아직 존재하지 않는다.
    # None은 "없다"이고 빈 문자열은 여전히 오류다 — 후자는 대사를 잃어버린 커밋 경로다.
    character_dialogue: str | None = None
    prior_chapter_transcripts: tuple[ChapterDialogueArchive, ...] = ()

    def __post_init__(self) -> None:
        _validate_common_input(
            chapter_key=self.chapter_key,
            scene_key=self.scene_key,
            history=self.history,
        )
        _validate_prior_chapter_transcripts(self.prior_chapter_transcripts)
        if not self.current_user_message.strip():
            raise ValueError("assessment source messages must not be empty")
        if self.character_dialogue is not None and not self.character_dialogue.strip():
            raise ValueError("assessment character dialogue must be nonblank when present")
```

- [ ] **Step 4: `split_assessment.py`의 직렬화를 고친다**

```python
    pair_fields: dict[str, str] = {"userMessage": prompt_input.current_user_message.strip()}
    if prompt_input.character_dialogue is not None:
        pair_fields["characterDialogue"] = prompt_input.character_dialogue.strip()
    # sort_keys=True라서 두 키가 모두 있을 때의 출력은 기존과 바이트 동일하다.
    current_pair = json.dumps(pair_fields, ensure_ascii=False, sort_keys=True)
```

- [ ] **Step 5: `assessment_input.py`에 커밋 전 빌더를 더한다**

```python
def build_pending_assessment_prompt_input(
    snapshot: ChapterSnapshot,
    *,
    user_message: str,
    meeting_context: MeetingContext | None,
    prior_archives: tuple[ChapterDialogueArchive, ...] = (),
) -> AssessmentPromptInput:
    """아직 커밋되지 않은 턴의 assessor 입력(SDD 09 §8.2).

    `build_assessment_prompt_input`과 달리 전사에서 이번 턴을 찾지 않는다 — 아직 없다.
    history는 커밋된 턴 전부이고, 현재 사용자 발화는 admission이 받아 둔 원문이다.
    """

    return AssessmentPromptInput(
        chapter_key=snapshot.contract.chapter_key,
        scene_key=snapshot.contract.scene_key,
        meeting_context=meeting_context,
        history=history_from_turns(snapshot.dialogue_turns),
        current_user_message=user_message,
        character_dialogue=None,
        prior_chapter_transcripts=prior_archives,
    )
```

- [ ] **Step 6: fingerprint 테스트를 더하고 통과시킨다** — `tests/application/test_assessment_fingerprint.py`

```python
def test_committed_input_fingerprint_is_unchanged(persisted_run, committed_input):
    """Phase A 이전에 저장된 잡의 input_fingerprint가 그대로 재현돼야 복구가 산다."""
    assert assessment_input_fingerprint(persisted_run, 1, committed_input) == (
        "PIN_THE_EXISTING_HASH_FROM_THE_FIXTURE"
    )


def test_pending_and_retry_fingerprints_match(persisted_run):
    """같은 사용자 메시지·같은 history면 재시도가 이전 결과를 재사용할 수 있다."""
    first = build_pending_assessment_prompt_input(
        persisted_run.snapshot, user_message="오늘 커피 맛이 어때요?", meeting_context=None
    )
    second = build_pending_assessment_prompt_input(
        persisted_run.snapshot, user_message="오늘 커피 맛이 어때요?", meeting_context=None
    )
    assert assessment_input_fingerprint(persisted_run, 1, first) == (
        assessment_input_fingerprint(persisted_run, 1, second)
    )


def test_pending_fingerprint_differs_from_committed(persisted_run, committed_input):
    pending = build_pending_assessment_prompt_input(
        persisted_run.snapshot, user_message=committed_input.current_user_message,
        meeting_context=None,
    )
    assert assessment_input_fingerprint(persisted_run, 1, pending) != (
        assessment_input_fingerprint(persisted_run, 1, committed_input)
    )
```

첫 테스트의 `"PIN_THE_EXISTING_HASH_FROM_THE_FIXTURE"` 자리에는 **변경 전 코드에서 같은 픽스처로 계산한 실제 해시 문자열**을 넣는다. Step 3 전에 한 번 계산해 적어 두고, Step 3~5 뒤에 그 값이 유지되는지로 회귀를 잡는다.

- [ ] **Step 7: 나머지 생성 지점을 훑는다**

Run: `rg -n "character_dialogue=" --glob '*.py' src tests scripts`
`AssessmentPromptInput(...)`를 만드는 모든 자리가 여전히 키워드 인자를 쓰는지 확인한다. 위치 인자로 `prior_chapter_transcripts`를 넘기던 자리가 있으면 필드 순서가 바뀌었으므로 키워드로 고친다.

- [ ] **Step 8: 통과 확인과 커밋**

```bash
uv run pytest -q tests/domain/prompting tests/application/test_assessment_fingerprint.py
uv run ruff check && uv run ruff format --check
git add src/relationship_quest_chat/domain/prompting/split_inputs.py \
  src/relationship_quest_chat/domain/prompting/split_assessment.py \
  src/relationship_quest_chat/application/assessment_fingerprint.py \
  src/relationship_quest_chat/application/assessment_input.py \
  tests/domain/prompting/test_assessment_without_dialogue.py \
  tests/application/test_assessment_fingerprint.py
git commit -m "feat(prompting): assessor 입력에서 이번 턴 캐릭터 대사를 선택으로 만들어라"
```

---
## Task 3: 저장소 — 커밋 전 잡의 발행·claim·결합·고아 처리

**Files:**
- Modify: `src/relationship_quest_chat/ports/chapter_run_repository.py`(`AssessmentJob` 365, `StoredAssessmentResult` 448, `validate_assessment_result_contract` 491, 프로토콜 815–900)
- Modify: `src/relationship_quest_chat/adapters/storage/postgres/repository.py`(`_CLAIM_SQL` 238–259, `commit_turn` 780–825, `store_claimed_assessment_result` 2841–2945, `_enqueue` 3647)
- Modify: `src/relationship_quest_chat/adapters/storage/in_memory.py`(`_assessment_jobs`·`_assessment_results` 349, `claim_assessment_jobs` 1827, `project_assessment_results` 2002)
- Test: `tests/integration/assessment/test_parallel_assessment_postgres.py`(신규, `pg`), `tests/adapters/storage/test_in_memory_parallel_assessment.py`(신규)

**Consumes (Task 1):** `assessment_jobs.client_message_id`·`dialogue_committed_at`, 상태 `PENDING_DIALOGUE`·`ORPHANED`, `assessment_results.client_message_id`.
**Consumes (Task 2):** `build_pending_assessment_prompt_input`, `AssessmentPromptInput.character_dialogue: str | None`.

**Interfaces (Produces):**

```python
# ports/chapter_run_repository.py
@dataclass(frozen=True, slots=True)
class AssessmentJob:
    run_id: str
    turn_no: int
    attempts: int
    claim_version: int
    queue_age_seconds: float | None = None
    retry_elapsed_seconds: float = 0.0
    # 커밋 전 잡이면 이 둘이 채워진다. dialogue_committed=False인 잡의 입력은
    # build_pending_assessment_prompt_input이 만든다.
    client_message_id: str | None = None
    dialogue_committed: bool = True


@dataclass(frozen=True, slots=True)
class StoredAssessmentResult:
    turn_no: int
    assessment: TurnAssessment
    assessor_version: str
    relationship_rule_set_version: str
    input_fingerprint: str
    content_ref: AggregateVersionRef
    client_message_id: str | None = None


def validate_assessment_result_contract(
    *,
    result: StoredAssessmentResult,
    character_uid: UUID,
    chapter_uid: UUID,
    content: RunContentBundle,
    assessor_version: str | None,
    has_dialogue: bool,
    requires_committed_dialogue: bool = True,
) -> None: ...


class ChapterRunRepository(Protocol):
    def enqueue_pending_dialogue_assessment(
        self, run_id: str, *, turn_no: int, client_message_id: str
    ) -> bool:
        """대사 커밋 전 잡을 만든다. True는 새로 썼다는 뜻, False는 같은
        client_message_id의 잡이 이미 있어 재사용한다는 뜻이다."""
        ...

    def orphan_pending_dialogue_assessment(
        self, run_id: str, *, client_message_id: str
    ) -> None:
        """대사 생성이 영구 실패한 턴의 잡을 ORPHANED로 표시한다. 결과는 지우지 않는다."""
        ...
```

`commit_turn`의 시그니처는 바뀌지 않는다. `enqueue_assessment=True`일 때 내부에서 커밋 전 잡을 먼저 찾고, 있으면 승격시키고 없으면 기존처럼 새 `PENDING` 잡을 만든다.

**Steps:**

- [ ] **Step 1: 실패 테스트를 쓴다** — `tests/integration/assessment/test_parallel_assessment_postgres.py`

```python
import pytest

pytestmark = pytest.mark.pg


def test_assessment_before_dialogue_commit_is_joined_on_commit(store, active_run):
    """SDD 09 §8.3: 평가가 먼저 끝나도 원장에는 커밋 뒤에만 들어간다."""
    repo = store.repository
    assert repo.enqueue_pending_dialogue_assessment(
        active_run.run_id, turn_no=1, client_message_id="cm-1"
    )
    (job,) = repo.claim_assessment_jobs(batch=1, lease_seconds=30)
    assert job.dialogue_committed is False
    assert job.client_message_id == "cm-1"
    repo.store_claimed_assessment_result(
        active_run.run_id, result=result_for(job, client_message_id="cm-1"),
        claim_version=job.claim_version,
    )
    # 커밋 전: 결과는 저장돼 있지만 원장은 움직이지 않았다.
    assert repo.load_run(active_run.run_id).snapshot.assessed_through_turn == 0

    commit_one_turn(store, active_run, client_message_id="cm-1")
    project_until_quiet(store, active_run.run_id)
    snapshot = repo.load_run(active_run.run_id).snapshot
    assert snapshot.assessed_through_turn == 1
    assert len(snapshot.assessment_submissions) == 1


def test_assessment_after_dialogue_commit_applies_once(store, active_run):
    """늦게 끝난 평가도 정확히 한 번만 적용된다(EvidenceAppendBoundary)."""
    repo = store.repository
    repo.enqueue_pending_dialogue_assessment(
        active_run.run_id, turn_no=1, client_message_id="cm-1"
    )
    commit_one_turn(store, active_run, client_message_id="cm-1")
    (job,) = repo.claim_assessment_jobs(batch=1, lease_seconds=30)
    assert job.dialogue_committed is True
    repo.store_claimed_assessment_result(
        active_run.run_id, result=result_for(job, client_message_id="cm-1"),
        claim_version=job.claim_version,
    )
    project_until_quiet(store, active_run.run_id)
    project_until_quiet(store, active_run.run_id)  # 두 번 돌려도 한 번만 적용된다
    snapshot = repo.load_run(active_run.run_id).snapshot
    assert snapshot.assessed_through_turn == 1
    assert len(snapshot.assessment_submissions) == 1


def test_orphaned_assessment_is_reused_on_retry(store, active_run):
    """같은 client_message_id의 재시도는 이미 값을 치른 평가를 다시 부르지 않는다."""
    repo = store.repository
    repo.enqueue_pending_dialogue_assessment(
        active_run.run_id, turn_no=1, client_message_id="cm-1"
    )
    (job,) = repo.claim_assessment_jobs(batch=1, lease_seconds=30)
    repo.store_claimed_assessment_result(
        active_run.run_id, result=result_for(job, client_message_id="cm-1"),
        claim_version=job.claim_version,
    )
    repo.orphan_pending_dialogue_assessment(active_run.run_id, client_message_id="cm-1")

    assert repo.enqueue_pending_dialogue_assessment(
        active_run.run_id, turn_no=1, client_message_id="cm-1"
    ) is False
    assert repo.claim_assessment_jobs(batch=5, lease_seconds=30) == ()
    commit_one_turn(store, active_run, client_message_id="cm-1")
    project_until_quiet(store, active_run.run_id)
    assert repo.load_run(active_run.run_id).snapshot.assessed_through_turn == 1


def test_orphaned_result_is_discarded_for_a_different_message(store, active_run):
    """사용자가 다른 문장을 다시 보내면 이전 평가는 그 턴의 것이 아니다."""
    repo = store.repository
    repo.enqueue_pending_dialogue_assessment(
        active_run.run_id, turn_no=1, client_message_id="cm-1"
    )
    (job,) = repo.claim_assessment_jobs(batch=1, lease_seconds=30)
    repo.store_claimed_assessment_result(
        active_run.run_id, result=result_for(job, client_message_id="cm-1"),
        claim_version=job.claim_version,
    )
    repo.orphan_pending_dialogue_assessment(active_run.run_id, client_message_id="cm-1")

    assert repo.enqueue_pending_dialogue_assessment(
        active_run.run_id, turn_no=1, client_message_id="cm-2"
    )
    (retry,) = repo.claim_assessment_jobs(batch=1, lease_seconds=30)
    assert retry.client_message_id == "cm-2"


def test_finalize_barrier_excludes_pending_dialogue_jobs(store, active_run):
    """정산 barrier는 커밋된 턴까지만 본다 — 커밋 전 잡이 barrier를 붙잡지 않는다."""
    repo = store.repository
    commit_turns(store, active_run, count=3)
    drain_assessments(store, active_run.run_id)
    repo.enqueue_pending_dialogue_assessment(
        active_run.run_id, turn_no=4, client_message_id="cm-4"
    )
    assert repo.load_run(active_run.run_id).snapshot.assessed_through_turn == 3
    assert repo.pending_assessment_count(active_run.run_id) == 0
```

`result_for`·`commit_one_turn`·`commit_turns`·`drain_assessments`·`project_until_quiet`은 `tests/integration/assessment/test_projection_postgres.py`가 이미 쓰는 헬퍼다. 없는 것은 `tests/support/assessment_seed.py`로 추출해 공유한다.

- [ ] **Step 2: 실패를 확인한다**

Run: pg 빠른 루프로 `uv run pytest -q -m pg tests/integration/assessment/test_parallel_assessment_postgres.py`
Expected: FAIL — `AttributeError: 'PostgresChapterRunRepository' object has no attribute 'enqueue_pending_dialogue_assessment'`

- [ ] **Step 3: 발행 SQL을 구현한다**

```python
_ENQUEUE_PENDING_DIALOGUE_SQL = sa.text(
    """
    INSERT INTO runtime.assessment_jobs(run_id, turn_no, status, client_message_id)
    VALUES (:run_id, :turn_no, 'PENDING_DIALOGUE', :client_message_id)
    ON CONFLICT (run_id, turn_no) DO UPDATE
       SET client_message_id = EXCLUDED.client_message_id,
           status = 'PENDING_DIALOGUE',
           attempts = 0, claim_version = 0,
           next_retry_at = NULL, retry_started_at = NULL,
           last_failure_kind = NULL, last_failure_retryable = NULL,
           input_fingerprint = NULL, lease_expires_at = NULL,
           dialogue_committed_at = NULL, updated_at = now()
     WHERE assessment_jobs.status = 'ORPHANED'
       AND assessment_jobs.client_message_id IS DISTINCT FROM EXCLUDED.client_message_id
    RETURNING client_message_id
    """
)
```

```python
    def enqueue_pending_dialogue_assessment(
        self, run_id: str, *, turn_no: int, client_message_id: str
    ) -> bool:
        """RETURNING이 비면 같은 키의 잡이 이미 있다는 뜻이다 — 그 결과를 재사용한다."""

        with self._engine.begin() as conn:
            header = self._header(conn, run_id)
            if header.assessor_version is None:
                return False  # assessment 계약이 없는 챕터(자유 통화)
            written = conn.execute(
                _ENQUEUE_PENDING_DIALOGUE_SQL,
                {
                    "run_id": run_id,
                    "turn_no": turn_no,
                    "client_message_id": client_message_id,
                },
            ).scalar_one_or_none()
            if written is None:
                return False
            # 다른 사용자 메시지가 이 턴 번호를 물려받았다. 이전 평가는 이 턴의 것이 아니다.
            conn.execute(
                sa.delete(schema.assessment_results).where(
                    schema.assessment_results.c.run_id == run_id,
                    schema.assessment_results.c.turn_no == turn_no,
                    schema.assessment_results.c.client_message_id.is_not(None),
                    schema.assessment_results.c.client_message_id != client_message_id,
                )
            )
            return True

    def orphan_pending_dialogue_assessment(
        self, run_id: str, *, client_message_id: str
    ) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.update(schema.assessment_jobs)
                .where(
                    schema.assessment_jobs.c.run_id == run_id,
                    schema.assessment_jobs.c.client_message_id == client_message_id,
                    schema.assessment_jobs.c.dialogue_committed_at.is_(None),
                )
                .values(status="ORPHANED", lease_expires_at=None, updated_at=sa.func.now())
            )
```

- [ ] **Step 4: claim이 커밋 전 잡도 집게 한다**

`_CLAIM_SQL`의 `WHERE j.status = 'PENDING'`을 `WHERE j.status IN ('PENDING','PENDING_DIALOGUE')`로 바꾸고, `RETURNING`에 `client_message_id, dialogue_committed_at`을 더한다. 같은 트랜잭션의 재조회 `select`에도 두 컬럼을 더해 `AssessmentJob(client_message_id=..., dialogue_committed=row.dialogue_committed_at is not None)`을 채운다. **`status`는 `RUNNING`으로 덮어쓰므로 커밋 전이라는 사실은 `dialogue_committed_at`으로만 판별된다** — 이것이 Task 1에서 상태가 아닌 별도 컬럼을 방아쇠로 삼은 이유다.

- [ ] **Step 5: 결과 저장이 커밋 전 턴을 허용하게 한다**

`store_claimed_assessment_result`는 `validate_assessment_result_contract(..., requires_committed_dialogue=False)`로 부르고, `assessment_results`에 `client_message_id`를 함께 쓴다. `validate_assessment_result_contract`의 해당 줄은 다음이 된다.

```python
    if result.turn_no <= 0 or (requires_committed_dialogue and not has_dialogue):
        raise ChapterRepositoryError("stored assessment result has no committed dialogue turn")
```

`validate_stored_assessment_result`(projection 경로가 부른다)는 기본값 `True`를 그대로 쓴다 — projection은 커밋된 턴만 적용해야 하고, 그 엄격함이 §8.3의 두 번째 불변식이다.

- [ ] **Step 6: `commit_turn`이 커밋 전 잡을 승격시키게 한다**

```python
_JOIN_PENDING_DIALOGUE_SQL = sa.text(
    """
    UPDATE runtime.assessment_jobs AS j
       SET dialogue_committed_at = now(),
           updated_at = now(),
           next_retry_at = CASE WHEN j.status IN ('PENDING_DIALOGUE','ORPHANED')
                                THEN NULL ELSE j.next_retry_at END,
           status = CASE
             WHEN j.status IN ('PENDING_DIALOGUE','ORPHANED') AND EXISTS (
               SELECT 1 FROM runtime.assessment_results r
                WHERE r.run_id = j.run_id AND r.turn_no = j.turn_no
                  AND r.client_message_id = j.client_message_id)
               THEN 'DONE'
             WHEN j.status IN ('PENDING_DIALOGUE','ORPHANED') THEN 'PENDING'
             ELSE j.status END
     WHERE j.run_id = :run_id AND j.turn_no = :turn_no
       AND j.client_message_id = :client_message_id
    RETURNING j.status
    """
)
```

`commit_turn` 810–815행의 분기를 다음으로 바꾼다.

```python
            if enqueue_assessment and turn_no is not None and header.assessor_version is not None:
                joined = (
                    None
                    if client_message_id is None
                    else conn.execute(
                        _JOIN_PENDING_DIALOGUE_SQL,
                        {
                            "run_id": run_id,
                            "turn_no": turn_no,
                            "client_message_id": client_message_id,
                        },
                    ).scalar_one_or_none()
                )
                if joined is None:
                    # 병렬 발행이 없었던 경로(레거시 동기 턴)는 예전 그대로다.
                    self._enqueue(conn, run_id, turn_no)
                else:
                    from relationship_quest_chat.adapters.storage.postgres.run_state_delivery import (
                        register_producer,
                    )
                    register_producer(
                        conn, run_id, f"assessment:{turn_no}", kind="assessment", turn_no=turn_no,
                    )
                    if joined == "DONE":
                        # 결과는 이미 있다. 원장 적용만 남았으므로 projection을 요청한다.
                        self._request_projection(conn, run_id)
```

`_request_projection(conn, run_id)`은 `store_claimed_assessment_result`가 쓰는 `assessment_projection_jobs.requested_version + 1` 갱신(저장소 2939행)을 그대로 정적 메서드로 추출한 것이다. 두 호출 지점이 같은 문장을 쓰게 한다.

- [ ] **Step 7: in-memory 어댑터를 같은 계약으로 맞춘다**

`_assessment_jobs` 항목에 `client_message_id: str | None`과 `dialogue_committed: bool`을 더하고, 같은 네 메서드(`enqueue_pending_dialogue_assessment`·`orphan_pending_dialogue_assessment`·`claim_assessment_jobs`·`commit_turn`)가 PostgreSQL과 같은 값을 돌려주게 한다. 테스트는 `tests/adapters/storage/test_in_memory_parallel_assessment.py`에 계약 동등성 4건을 둔다: 발행이 True/False를 구분한다, 고아 잡은 claim되지 않는다, 커밋이 잡을 승격시킨다, **커밋 전 잡은 `pending_assessment_count`에 세지 않는다.** 동시성·크래시 복구는 여기서 보지 않는다.

네 번째 항목은 두 어댑터가 실제로 갈라지는 지점이라 따로 적는다. PostgreSQL의 `pending_assessment_count`는 `capacity_counters`의 `assessment_run:<run_id>` 눈금을 읽고, 그 눈금은 크레딧이 `ASSESSMENT` 상태일 때만 오른다(`migrations/sql/0020_assessment_counters.sql`의 `account_assessment_credit`). Task 1이 크레딧 이전을 대사 커밋까지 미루므로 커밋 전 잡은 이 눈금을 건드리지 않는다 — 그래서 per-run 예산 `MAX_PENDING_ASSESSMENTS = 3`과 generation admission의 `ASSESSMENT_BACKLOG` 거절이 병렬화 때문에 한 턴 일찍 걸리는 일이 없다. **이것이 크레딧 이전을 대사 커밋까지 미룬 두 번째 이유다.** 반면 in-memory 구현(`in_memory.py:1625`)은 `job.turn_no > assessed_through_turn`인 잡을 그냥 세므로, 고치지 않으면 커밋 전 잡까지 포함해 두 어댑터가 다른 수를 낸다. `job.dialogue_committed`가 False인 잡을 제외하도록 그 합산 조건을 좁힌다.

- [ ] **Step 8: 통과 확인**

```bash
uv run pytest -q -m pg tests/integration/assessment tests/adapters/storage
uv run pytest -q -p no:cacheprovider tests/adapters/storage/test_in_memory_parallel_assessment.py tests/application
```

- [ ] **Step 9: 커밋**

```bash
git add src/relationship_quest_chat/ports/chapter_run_repository.py \
  src/relationship_quest_chat/adapters/storage/postgres/repository.py \
  src/relationship_quest_chat/adapters/storage/in_memory.py \
  tests/integration/assessment/test_parallel_assessment_postgres.py \
  tests/adapters/storage/test_in_memory_parallel_assessment.py tests/support/assessment_seed.py
git commit -m "feat(assessment): 대사 커밋 전 잡의 발행·claim·결합 경로를 열어라"
```

---
## Task 4: 접수 경로 배선 — admission 직후 발행, 실패 시 고아 처리, 워커의 커밋 전 입력

**Files:**
- Modify: `src/relationship_quest_chat/application/inline_generation.py`(admission 180–290, 실패 종단 1300–1330)
- Modify: `src/relationship_quest_chat/application/turn_intake.py`(`commit_turn` 호출 300–325)
- Modify: `src/relationship_quest_chat/assessment_worker/loop.py`(`_assess` 호출부 290–300)
- Test: `tests/integration/assessment/test_parallel_intake_postgres.py`(신규, `pg`), `tests/integration/worker/test_assessment_worker.py`

**Consumes (Task 3):** `enqueue_pending_dialogue_assessment`·`orphan_pending_dialogue_assessment`·`AssessmentJob.dialogue_committed`·`AssessmentJob.client_message_id`.
**Consumes (Task 2):** `build_pending_assessment_prompt_input`.

**스펙 정정 — 발행 지점:** SDD 09 §8.2.2는 "사용자 메시지 접수(`turn_intake`)에서" 잡을 만들라고 적었다. 실제 코드에서 사용자 원문을 durable하게 들고 있는 접수 지점은 `enqueue_generation_attempt`가 만든 `generation_jobs` 행(`user_text`·`client_message_id`·`turn_no`)이고, 워커는 다른 프로세스라 그 행으로만 입력을 재구성할 수 있다. 그래서 병렬 발행은 `inline_generation`의 admission 직후에 둔다. `turn_intake.send_message`의 동기 경로는 generation 잡을 만들지 않으므로 예전처럼 커밋 시점에 `PENDING` 잡을 만든다 — Task 3 Step 6의 `joined is None` 분기가 그 경로다.

**Interfaces (Produces):**
- admission이 성공한 직후 `(run_id, turn_no, client_message_id)`로 `PENDING_DIALOGUE` 잡이 존재한다.
- `InlineGenerationSession`의 영구 실패 종단(`failed` 이벤트 확정)에서 같은 `client_message_id`의 잡이 `ORPHANED`가 된다.
- 워커의 `_assess`는 `job.dialogue_committed`가 False면 `build_pending_assessment_prompt_input(persisted.snapshot, user_message=<generation_jobs.user_text>, ...)`를 쓴다.

**Steps:**

- [ ] **Step 1: 실패 테스트를 쓴다** — `tests/integration/assessment/test_parallel_intake_postgres.py`

```python
import pytest

pytestmark = pytest.mark.pg


def test_admission_creates_the_assessment_job_before_the_dialogue(store, active_run):
    """대사가 커밋되기 전에 평가가 이미 큐에 있어야 병렬이라고 부를 수 있다."""
    store.enqueue_generation_attempt(
        active_run.run_id, "cm-1", user_text="오늘 커피 맛이 어때요?",
    )
    (job,) = store.repository.claim_assessment_jobs(batch=1, lease_seconds=30)
    assert job.turn_no == 1
    assert job.client_message_id == "cm-1"
    assert job.dialogue_committed is False
    assert store.repository.load_run(active_run.run_id).snapshot.dialogue_turns == ()


def test_free_chat_admission_creates_no_assessment_job(store, free_chat_run):
    """assessment 계약이 없는 챕터는 병렬 잡도 만들지 않는다."""
    store.enqueue_generation_attempt(free_chat_run.run_id, "cm-1", user_text="안녕")
    assert store.repository.claim_assessment_jobs(batch=5, lease_seconds=30) == ()


def test_permanent_generation_failure_orphans_the_job(store, active_run, failing_provider):
    """대사가 없으면 평가 결과는 갈 곳이 없다. 버리지 않고 고아로 남긴다."""
    run_inline_generation_to_failure(store, active_run, client_message_id="cm-1")
    assert store.repository.claim_assessment_jobs(batch=5, lease_seconds=30) == ()
    assert job_status(store, active_run.run_id, turn_no=1) == "ORPHANED"


def test_worker_assesses_a_pending_dialogue_job_without_character_dialogue(
    store, active_run, recording_provider
):
    """커밋 전 잡의 프롬프트에는 이번 턴 캐릭터 대사가 들어가면 안 된다."""
    store.enqueue_generation_attempt(
        active_run.run_id, "cm-1", user_text="오늘 커피 맛이 어때요?",
    )
    run_one_assessment_worker_tick(store)
    compiled = recording_provider.last_request
    assert "characterDialogue" not in compiled.messages[-1].content
    assert "오늘 커피 맛이 어때요?" in compiled.messages[-1].content
```

- [ ] **Step 2: 실패를 확인한다**

Run: pg 빠른 루프로 `uv run pytest -q -m pg tests/integration/assessment/test_parallel_intake_postgres.py`
Expected: FAIL — 첫 테스트가 `claim_assessment_jobs`에서 빈 튜플을 받아 unpack에 실패한다.

- [ ] **Step 3: admission 직후 발행을 넣는다**(`inline_generation.py`)

admission이 성공해 `GenerationJob`을 손에 쥔 직후, 같은 요청 안에서 다음을 부른다.

```python
        if self._assessment_contract_exists(record):
            # 대사와 평가는 여기서 갈라진다. 실패해도 대사는 계속 간다 —
            # 평가를 못 만든 턴은 커밋 시점에 예전 경로(PENDING 잡)로 회수된다.
            try:
                self._repository.enqueue_pending_dialogue_assessment(
                    job.run_id, turn_no=job.turn_no, client_message_id=job.client_message_id,
                )
            except ChapterRepositoryError:
                LOGGER.exception(
                    "parallel assessment enqueue failed for %s turn %d; falling back to "
                    "commit-time enqueue", job.run_id, job.turn_no,
                )
```

`_assessment_contract_exists(record)`는 `record.chapter_content.prompt_bundle.assessment is not None`이며, `turn_intake` 316행이 `enqueue_assessment`에 쓰는 것과 같은 판정이다. 중복을 막기 위해 그 판정을 `run_support.has_assessment_contract(chapter_content) -> bool`로 뽑아 두 곳이 같이 쓴다.

- [ ] **Step 4: 영구 실패에서 고아 처리를 넣는다**

`inline_generation.py`의 실패 확정 지점(1322행 근처, `failed` 종단이 확정되고 `resolution="failed"`를 기록하는 자리)에서 다음을 부른다.

```python
            self._repository.orphan_pending_dialogue_assessment(
                self.job.run_id, client_message_id=self.job.client_message_id,
            )
```

재시도 가능한 실패(다음 attempt가 같은 `client_message_id`로 다시 온다)에서는 부르지 않는다 — 그 잡은 계속 유효하다. **종단이 확정된 실패에서만** 부른다.

- [ ] **Step 5: 워커가 커밋 전 입력을 만들게 한다**(`assessment_worker/loop.py`)

`_assess` 안에서 입력을 만드는 자리를 다음으로 나눈다.

```python
        if job.dialogue_committed:
            prompt_input = build_assessment_prompt_input(
                persisted.snapshot, turn_no=job.turn_no,
                meeting_context=meeting_context, prior_archives=prior_archives,
            )
        else:
            pending = self._repository.generation_job_for_client_message(
                job.run_id, job.client_message_id,
            )
            if pending is None:
                # 접수는 있었는데 생성 잡이 사라졌다. 입력을 지어낼 수 없다.
                self._fail(job, retry_delay_seconds=None, failure_kind="permanent")
                return
            prompt_input = build_pending_assessment_prompt_input(
                persisted.snapshot, user_message=pending.user_text,
                meeting_context=meeting_context, prior_archives=prior_archives,
            )
```

`generation_job_for_client_message(run_id, client_message_id) -> GenerationJob | None`은 포트에 새로 더한다. PostgreSQL 구현은 `generation_jobs`의 부분 유니크 `(run_id, client_message_id)` 조회 하나이고, in-memory는 딕셔너리 조회 하나다.

- [ ] **Step 6: 결과에 `client_message_id`를 싣는다**

워커가 만드는 `StoredAssessmentResult`에 `client_message_id=job.client_message_id`를 넣는다. 레거시 경로의 잡은 `None`이므로 값이 그대로 `None`이 되고, Task 3 Step 6의 결합 조건(`r.client_message_id = j.client_message_id`)은 두 쪽이 모두 NULL이면 매칭되지 않는다 — 레거시 잡은 애초에 `_JOIN_PENDING_DIALOGUE_SQL`의 `WHERE`에 걸리지 않으므로 문제가 없다.

- [ ] **Step 7: 통과 확인**

```bash
uv run pytest -q -m pg tests/integration/assessment tests/integration/inline_generation
uv run pytest -q -p no:cacheprovider tests/application tests/integration/worker
```

- [ ] **Step 8: 커밋**

```bash
git add src/relationship_quest_chat/application/inline_generation.py \
  src/relationship_quest_chat/application/run_support.py \
  src/relationship_quest_chat/application/turn_intake.py \
  src/relationship_quest_chat/assessment_worker/loop.py \
  src/relationship_quest_chat/ports/chapter_run_repository.py \
  src/relationship_quest_chat/adapters/storage/postgres/repository.py \
  src/relationship_quest_chat/adapters/storage/in_memory.py \
  tests/integration/assessment/test_parallel_intake_postgres.py \
  tests/integration/worker/test_assessment_worker.py
git commit -m "feat(assessment): 사용자 메시지 접수와 동시에 평가를 띄워라"
```

---

## Task 5: `assessment_ready` 이벤트 발행과 재생

**Files:**
- Modify: `src/relationship_quest_chat/domain/turn_output.py`(`GenerationEventType` 128–140)
- Modify: `src/relationship_quest_chat/adapters/storage/postgres/repository.py`(`project_assessment_results` 2976–3090, `_insert_generation_event` 2614)
- Modify: `src/relationship_quest_chat/adapters/http/generation_sse.py`(`closes_generation_stream` 199–224)
- Modify: `docs/deployment/chat-svc-internal-api.md`(§`GET /v1/runs/{runId}/events`)
- Test: `tests/integration/assessment/test_assessment_ready_postgres.py`(신규, `pg`), `tests/adapters/http/test_generation_sse.py`

**Consumes (Task 3·4):** 커밋 전 잡이 projection까지 도달하는 경로, `run_support.affinity_payload`, `run_support.reaction`(Phase A 산출물).

**Interfaces (Produces):**
- `GenerationEventType.ASSESSMENT_READY = "assessment_ready"`. **종단 이벤트가 아니다** — `TERMINAL_GENERATION_EVENTS`에 넣지 않는다.
- `generation_events`에 한 행으로 저장되므로 `Last-Event-ID` 재생이 그대로 동작한다.
- payload: `{"attempt": <int>, "turnNo": <int>, "affinity": <affinity 블록 | null>, "reaction": <reaction 블록>}`
- 발행 시점: evidence가 원장에 적용된 **그 트랜잭션 안**이다. 이벤트가 있으면 점수는 이미 원장에 있다.

**Steps:**

- [ ] **Step 1: 실패 테스트를 쓴다** — `tests/integration/assessment/test_assessment_ready_postgres.py`

```python
import pytest

pytestmark = pytest.mark.pg


def test_assessment_ready_is_published_after_the_ledger_moves(store, active_run):
    """사용자에게 보이는 값은 언제나 원장에 반영된 값이다(SDD 09 §8.2.5)."""
    turn = play_one_assessed_turn(store, active_run, client_message_id="cm-1")
    events = store.generation_events(active_run.run_id, user_id=active_run.user_id)
    ready = [event for event in events if event.event_type == "assessment_ready"]
    assert len(ready) == 1
    assert ready[0].payload["turnNo"] == turn
    snapshot = store.repository.load_run(active_run.run_id).snapshot
    assert ready[0].payload["affinity"] == affinity_payload(snapshot)
    assert ready[0].payload["reaction"]["label"] in {
        "관심", "배려", "매력", "진심", "확신", "변화 없음",
    }


def test_assessment_ready_may_precede_output_ready(store, active_run, slow_dialogue_provider):
    """앱은 순서를 가정하면 안 된다. 그 사실을 테스트가 못 박는다."""
    order = play_turn_with_fast_assessment(store, active_run, client_message_id="cm-1")
    assert order.index("assessment_ready") < order.index("output_ready")


def test_assessment_ready_is_replayable(store, active_run):
    """연결이 끊겨도 Last-Event-ID 다음부터 같은 프레임이 다시 온다."""
    play_one_assessed_turn(store, active_run, client_message_id="cm-1")
    events = store.generation_events(active_run.run_id, user_id=active_run.user_id)
    ready = next(event for event in events if event.event_type == "assessment_ready")
    replayed = store.generation_events(
        active_run.run_id, user_id=active_run.user_id, after_event_id=ready.event_id - 1,
    )
    assert replayed[0].event_id == ready.event_id
    assert replayed[0].payload == ready.payload


def test_assessment_ready_does_not_close_the_stream(store, active_run):
    """칩이 도착했다고 대사 스트림을 닫으면 사용자가 대사를 못 받는다."""
    event = assessment_ready_event(store, active_run, client_message_id="cm-1")
    assert closes_generation_stream(
        store, active_run.run_id, event, user_id=active_run.user_id,
    ) is False
```

- [ ] **Step 2: 실패를 확인한다**

Run: pg 빠른 루프로 `uv run pytest -q -m pg tests/integration/assessment/test_assessment_ready_postgres.py`
Expected: FAIL — `assessment_ready` 이벤트가 하나도 없어 `len(ready) == 1`이 깨진다.

- [ ] **Step 3: 이벤트 타입을 더한다**

```python
class GenerationEventType(StrEnum):
    ACCEPTED = "accepted"
    SENTENCE = "sentence"
    OUTPUT_READY = "output_ready"
    ASSESSMENT_READY = "assessment_ready"
    FAILED = "failed"


# assessment_ready는 여기 들어가지 않는다. 평가는 대사 스트림의 끝이 아니다.
TERMINAL_GENERATION_EVENTS = frozenset(
    {GenerationEventType.OUTPUT_READY, GenerationEventType.FAILED}
)
```

`closes_generation_stream`은 이미 `TERMINAL_GENERATION_EVENTS`만 보므로 코드 변경 없이 False를 낸다. Step 1의 마지막 테스트가 그 사실을 회귀로 고정한다.

- [ ] **Step 4: projection 트랜잭션 안에서 발행한다**

`project_assessment_results`의 projector 콜백이 돌려준 `after` 스냅샷으로 커서가 전진한 턴들을 안다. 커서를 쓰는 `UPDATE` 바로 뒤, 같은 `conn` 위에서 전진한 턴마다 한 행을 넣는다.

```python
    def _publish_assessment_ready(
        self, conn: sa.Connection, run_id: str, *, before_cursor: int, after: ChapterSnapshot,
    ) -> None:
        """원장이 움직인 턴마다 하나씩. 같은 트랜잭션이라 이벤트와 점수가 갈라지지 않는다."""

        for turn_no in range(before_cursor + 1, after.assessed_through_turn + 1):
            row = conn.execute(
                sa.select(schema.generation_jobs)
                .where(
                    schema.generation_jobs.c.run_id == run_id,
                    schema.generation_jobs.c.turn_no == turn_no,
                )
                .order_by(schema.generation_jobs.c.job_id)
            ).mappings().first()
            if row is None:
                # 레거시 동기 경로에는 generation 잡이 없다. 그 run의 칩은 run DTO로만 간다.
                continue
            self._insert_generation_event(
                conn, row, "assessment_ready",
                {
                    "attempt": int(row["attempts"]),
                    "turnNo": turn_no,
                    **assessment_ready_payload(
                        after, turn_no=turn_no, assessment=_submission_for(after, turn_no),
                    ),
                },
            )
```

`_submission_for(snapshot, turn_no)`은 `snapshot.assessment_submissions`에서 그 턴의 `TurnAssessment`를 찾는 한 줄짜리 헬퍼다(projection이 막 적용한 턴이므로 반드시 있다). `_insert_generation_event`는 `event_type == "accepted"`나 pinned `output_ready`일 때만 admission 부기를 건드리므로, `assessment_ready`는 순수 INSERT로 지나간다. `append_generation_event`(claim 검증이 있는 공개 메서드)는 쓰지 않는다 — 발행 주체가 워커의 generation claim이 아니기 때문이다.

- [ ] **Step 5: payload 조립기를 `run_support`에 둔다**

```python
def assessment_ready_payload(
    snapshot: ChapterSnapshot, *, turn_no: int, assessment: TurnAssessment,
) -> dict[str, Any]:
    """assessment_ready와 output_ready가 같이 쓰는 한 턴의 공략도 payload(SDD 09 §7)."""

    resolved = affinity_ledger(snapshot)
    if resolved is None:
        return {"affinity": None, "reaction": None}
    ledger, _gate, rules = resolved
    turn_affinity = next((t for t in ledger.turns if t.turn_no == turn_no), None)
    axes_before = axes_at(snapshot, turn_no - 1)
    return {
        "affinity": affinity_payload(snapshot),
        "reaction": reaction(
            axes_before, snapshot.state, assessment,
            turn_affinity=turn_affinity, rules=rules,
        ),
    }
```

`axes_at(snapshot, turn_no)`은 그 턴까지 적용된 4축을 돌려준다. `snapshot.relationship_events`를 턴 번호로 잘라 접는 순수 함수이며, 없으면 `run_support`에 새로 만든다 — `reaction`의 게이트 없는 분기가 4축 합을 읽기 때문에 필요하다.

- [ ] **Step 6: API 문서를 고친다**

`docs/deployment/chat-svc-internal-api.md`의 events 절에 `assessment_ready`를 더한다. 적어야 하는 것은 셋이다: payload 모양, 저장·재생 대상이라는 것, 그리고 **`output_ready`보다 먼저 올 수 있으므로 앱이 순서를 가정하면 안 된다**는 것.

- [ ] **Step 7: 통과 확인과 커밋**

```bash
uv run pytest -q -m pg tests/integration/assessment tests/adapters/storage
uv run pytest -q -p no:cacheprovider tests/adapters/http tests/application
git add src/relationship_quest_chat/domain/turn_output.py \
  src/relationship_quest_chat/adapters/storage/postgres/repository.py \
  src/relationship_quest_chat/application/run_support.py \
  docs/deployment/chat-svc-internal-api.md \
  tests/integration/assessment/test_assessment_ready_postgres.py \
  tests/adapters/http/test_generation_sse.py
git commit -m "feat(api): 평가가 끝난 턴에 assessment_ready 이벤트를 발행하라"
```

---
## Task 6: 턴 칩 전달 — `reaction`에 처음으로 제품 호출 지점을 준다

**Files:**
- Modify: `src/relationship_quest_chat/application/turn_intake.py`(`_enqueued_turn_dto` 320–350)
- Modify: `src/relationship_quest_chat/application/inline_generation.py`(`output_ready` payload 조립 960–970·1120–1200)
- Modify: `src/relationship_quest_chat/application/run_query.py`(`_dto` 96–110의 `reaction` 인자 경로)
- Modify: `docs/deployment/chat-svc-internal-api.md`(§Turn result DTO), `docs/deployment/platform-api-chat-contract.md`(요약 한 줄)
- Test: `tests/application/test_turn_chip.py`(신규), `tests/integration/assessment/test_assessment_ready_postgres.py`(확장)

**Consumes (Task 5):** `run_support.assessment_ready_payload`, `run_support.axes_at`.

**왜 이 태스크가 Phase B에 있는가:** Phase A는 `run_support.reaction`의 공략도 분기와 `PENALTY_DISPLAY_NAMES`와 표시명 규칙을 만들고 단위 테스트로 못 박았지만 제품 호출 지점을 일부러 주지 않았다(Phase A 계획 §완료 판정). 칩이 턴에 붙으려면 그 턴의 평가 결과가 턴 응답과 함께 가야 하고, 그 수송이 §8의 `assessment_ready`다. 이제 그것이 생겼으므로 여기서 닫는다.

**Interfaces (Produces):**
- `output_ready` payload에 `affinity`·`reaction` 키가 **평가가 이미 끝나 있을 때만** 붙는다. 끝나지 않았으면 키가 없고, 값은 `assessment_ready`로 따로 온다. 인라인 POST 스트림의 다른 프레임은 바뀌지 않는다(§7).
- `_enqueued_turn_dto`가 돌려주는 턴 결과 DTO의 `reaction`은 그 턴의 평가가 원장에 적용돼 있으면 채워지고, 아니면 `None`이다.

**Steps:**

- [ ] **Step 1: 실패 테스트를 쓴다** — `tests/application/test_turn_chip.py`

```python
def test_turn_dto_carries_the_chip_when_the_assessment_already_landed(assessed_run):
    """평가가 먼저 끝난 턴은 대사와 칩을 한 번에 돌려준다."""
    dto = assessed_run.send("오늘 커피 맛이 어때요?", client_message_id="cm-1")
    assert dto["reaction"]["label"] == "관심"
    assert dto["reaction"]["turnTotal"] > 0
    assert dto["affinity"]["lastTurn"]["turnNo"] == dto["turn"]["used"]


def test_turn_dto_omits_the_chip_when_the_assessment_is_still_running(pending_run):
    """아직 평가되지 않은 턴에 다른 턴의 움직임을 칩으로 붙이지 않는다."""
    dto = pending_run.send("오늘 커피 맛이 어때요?", client_message_id="cm-1")
    assert dto.get("reaction") is None


def test_chip_polarity_follows_the_turn_total_not_the_axes(penalised_run):
    """차감 턴의 칩은 차감 코드의 표시명을 쓴다(Phase A 규칙)."""
    dto = penalised_run.send("번호 줘요.", client_message_id="cm-1")
    assert dto["reaction"]["polarity"] == "NEGATIVE"
    assert dto["reaction"]["label"] == "과속"
    assert dto["reaction"]["category"] is None


def test_free_chat_turn_has_no_chip(free_chat_run):
    dto = free_chat_run.send("안녕", client_message_id="cm-1")
    assert dto.get("reaction") is None
    assert dto["affinity"] is None
```

- [ ] **Step 2: 실패를 확인한다**

Run: `uv run pytest -q tests/application/test_turn_chip.py`
Expected: FAIL — 첫 테스트가 `dto.get("reaction")`에서 `None`을 받는다(`_enqueued_turn_dto`가 지금 `reaction=None`을 고정으로 넘긴다).

- [ ] **Step 3: `_enqueued_turn_dto`를 고친다**

```python
    def _enqueued_turn_dto(
        self, rec: RunRecord, *, dialogue: str, prev: dict[str, int]
    ) -> dict[str, Any]:
        """이 턴의 대사와, 이미 원장에 반영된 경우에만 그 턴의 칩.

        `reaction`을 무조건 비우던 이유는 이 호출이 아무것도 평가하지 않았다는 것이었다.
        병렬 assessor가 생긴 뒤로는 그 전제가 항상 참은 아니다 — 평가가 대사보다 먼저
        끝나 커밋 트랜잭션에서 원장에 결합됐을 수 있다. 그래서 판정 기준은 "이 호출이
        평가했는가"가 아니라 "이 턴이 원장에 들어왔는가"다. 들어오지 않았으면 여전히
        None이다 — 다른 턴의 움직임을 이 턴의 칩으로 보고하는 일은 그대로 막는다.
        """

        snap = rec.snapshot
        turn_no = len(snap.dialogue_turns)
        chip = None
        if snap.assessed_through_turn >= turn_no:
            submission = next(
                (item for item in snap.assessment_submissions if item.turn_no == turn_no), None
            )
            if submission is not None:
                chip = assessment_ready_payload(
                    snap, turn_no=turn_no, assessment=submission.assessment,
                )["reaction"]
        dto = self._query._dto(
            rec,
            character_dialogue=dialogue,
            route="NORMAL_CHAT",
            reaction=chip,
            prev_axes=prev,
        )
        rec.prev_axes = _axes(rec.snapshot.state)
        return dto
```

- [ ] **Step 4: `output_ready`에 같은 payload를 싣는다**

`inline_generation`이 `output_ready` durable 이벤트의 payload를 만드는 자리에서, 커밋 직후 스냅샷의 `assessed_through_turn`이 이 턴에 닿아 있으면 `assessment_ready_payload(...)`의 두 키를 payload에 합친다. 닿아 있지 않으면 키를 넣지 않는다 — 없는 키와 `null`은 앱에서 다른 뜻이 된다.

- [ ] **Step 5: `assessment_ready` 중복 발행을 막는다**

`output_ready`가 이미 `affinity`를 실었다면 같은 턴의 `assessment_ready`는 사족이다. 그러나 두 프레임은 서로 다른 트랜잭션에서 태어나므로 "이미 실었다"를 발행 쪽이 알 수 없다. 중복 발행을 막는 대신 **둘 다 오는 것을 계약으로 못 박는다**: 두 프레임의 `affinity` 블록은 같은 원장에서 나오므로 값이 같고, 앱은 나중에 온 것으로 덮어써도 결과가 같다. 이 사실을 `test_output_ready_and_assessment_ready_agree`로 고정하고 API 문서에 한 줄 적는다.

```python
def test_output_ready_and_assessment_ready_agree(store, active_run):
    events = play_one_assessed_turn_and_collect(store, active_run, client_message_id="cm-1")
    ready = next(e for e in events if e.event_type == "output_ready")
    chip = next(e for e in events if e.event_type == "assessment_ready")
    if "affinity" in ready.payload:
        assert ready.payload["affinity"] == chip.payload["affinity"]
        assert ready.payload["reaction"] == chip.payload["reaction"]
```

- [ ] **Step 6: 문서와 통과 확인, 커밋**

```bash
uv run pytest -q -p no:cacheprovider tests/application tests/adapters/http
uv run pytest -q -m pg tests/integration/assessment
git add src/relationship_quest_chat/application/turn_intake.py \
  src/relationship_quest_chat/application/inline_generation.py \
  src/relationship_quest_chat/application/run_query.py \
  docs/deployment/chat-svc-internal-api.md docs/deployment/platform-api-chat-contract.md \
  tests/application/test_turn_chip.py \
  tests/integration/assessment/test_assessment_ready_postgres.py
git commit -m "feat(api): 턴 응답과 output_ready에 카테고리 칩을 실어라"
```

---

## Task 7: §8.4 페르소나 조각 실험과 확정

**Files:**
- Modify: `scripts/assessor_context_mode_compare.py`(`CONTEXT_MODES` 55, 컴파일 162–200, 보고 283–420)
- Modify: `src/relationship_quest_chat/domain/prompting/frame.py`(`_ASSESSMENT_OPTIONAL` 99, `AssessmentFrame` 411–425, 파서 597–615)
- Modify: `src/relationship_quest_chat/domain/prompting/split_assessment.py`(`assessment_scene_context` 157–200)
- Create(조건부): `data/prompt_frames/split-frame-r5-v31.json`
- Test: `tests/domain/prompting/test_persona_slice.py`(신규)
- Create: `outputs/assessor-persona-slice-20260915/report.md`(커밋하지 않는다)

**Consumes (Task 2):** `character_dialogue=None` 입력. 실험의 세 변형은 모두 이번 턴 캐릭터 대사 없이 돈다.

**Interfaces (Produces):**
- `AssessmentFrame.persona_slice: tuple[str, ...] = ()`. 값은 `"CAUSAL_CORE/VALUES"`·`"CAUSAL_CORE/NON_NEGOTIABLES"`·`"CAUSAL_CORE/BLIND_SPOTS"`·`"CAUSAL_CORE/FEARS"` 넷 중 부분집합이고, 프레임 JSON 키는 `assessment.personaSlice`다.
- 비어 있지 않으면 `assessment_scene_context`가 `[ASSESSMENT_CONTEXT]` 뒤에 `[CHARACTER_STANCE]` 블록을 붙인다. 내용은 `persona.core_psyche`의 `values`·`non_negotiables`·`blind_spots`·`fears`에서 선택된 섹션만 뽑아 `frame.context.character_context`의 기존 템플릿(`corePsycheValues` 등)으로 렌더한다.
- 비어 있으면 wire는 v30과 바이트 동일하다.

**Steps:**

- [ ] **Step 1: 실패 테스트를 쓴다** — `tests/domain/prompting/test_persona_slice.py`

```python
import pytest

from relationship_quest_chat.domain.prompting.frame import PromptFrameError


def test_empty_slice_leaves_the_scene_context_byte_identical(scene_context, persona):
    assert scene_context(persona_slice=()) == scene_context(persona_slice=None)


def test_slice_appends_only_the_named_sections(scene_context, persona):
    rendered = scene_context(persona_slice=("CAUSAL_CORE/VALUES", "CAUSAL_CORE/FEARS"))
    assert "[CHARACTER_STANCE]" in rendered
    assert "[CORE_PSYCHE_VALUES]" in rendered
    assert "[CORE_PSYCHE_FEARS]" in rendered
    assert "[CORE_PSYCHE_BLIND_SPOTS]" not in rendered
    # 말투와 일상 소재는 writer의 것이라 조각에 들어가지 않는다(설계 §10.3).
    assert "[BASE_EXPRESSION_VOICE]" not in rendered
    assert "[LIFE_CONVERSATION_MATERIAL]" not in rendered


def test_unknown_slice_section_is_rejected_at_frame_load():
    with pytest.raises(PromptFrameError, match="assessment.personaSlice"):
        load_frame_with(assessment={"personaSlice": ["CAUSAL_CORE/HOBBIES"]})
```

- [ ] **Step 2: 실패를 확인하고 구현한다**

Run: `uv run pytest -q tests/domain/prompting/test_persona_slice.py`
Expected: FAIL — `AssessmentFrame`에 `persona_slice`가 없다.

`_ASSESSMENT_OPTIONAL`에 `"personaSlice"`를 더하고, `AssessmentFrame`에 `persona_slice: tuple[str, ...] = ()`와 `__post_init__` 검증(허용 넷의 부분집합, 중복 없음)을 더하고, 파서에 `assessment["personaSlice"]` 분기를 더한다.

- [ ] **Step 3: 비교 스크립트에 세 번째 변형을 더한다**

`CONTEXT_MODES`를 `("scene", "scene+slice", "persona")`로 바꾼다. `compile`은 `mode`를 다음으로 해석한다: `scene`은 `context_mode="scene"`·`persona_slice=()`, `scene+slice`는 `context_mode="scene"`·`persona_slice=(네 섹션 전부)`, `persona`는 `context_mode="character"`. **세 변형 모두 `character_dialogue=None`으로 돈다** — 병렬 호출의 조건을 그대로 재현해야 비교가 의미를 갖는다.

- [ ] **Step 4: 30쌍 × 3변형 × 3회를 돌린다**

```bash
uv run --no-sync python scripts/assessor_context_mode_compare.py \
  --turns 1,2,3,4,5,6,7,8,9,10 --out-suffix persona-slice-20260915
```

같은 입력에도 이유 코드가 흔들리므로(설계 §10.2) 쌍당 3회 호출 평균으로 읽는다. 스크립트가 반복 호출을 지원하지 않으면 `--out-suffix`를 바꿔 세 번 돌리고 세 결과를 합산한다.

- [ ] **Step 5: 판정한다**

판정 규칙은 스펙이 이미 정해 두었다(§8.4): **판정 분포가 장면만과 같으면 조각을 넣지 않는다.** 구체적으로는 `scene`과 `scene+slice`의 이유 코드 집합 일치율이 3회 평균 95% 이상이면 조각을 도입하지 않는다. 결과와 근거를 `outputs/assessor-persona-slice-20260915/report.md`에 남긴다(이 파일은 커밋하지 않는다 — 원자료는 `outputs/`에 둔다는 Phase A 관례를 잇는다).

- [ ] **Step 6-A: 조각을 넣지 않기로 했다면**

frame 리비전을 올리지 않는다. `persona_slice` 필드와 렌더링 코드는 남긴다 — 기본값이 빈 튜플이라 wire가 움직이지 않고, 다음 실험이 코드를 다시 쓰지 않아도 된다. `docs/superpowers/specs/README.md`에 판정 결과 한 줄을 적는다.

- [ ] **Step 6-B: 조각을 넣기로 했다면**

`data/prompt_frames/split-frame-r5-v31.json`을 v30 + `assessment.personaSlice`로 저작하고 `uv run python -m scripts.db_ops.content_release bump --frame split-frame-r5-v31`로 활성 15챕터를 재발급한 뒤 `uv run python scripts/freeze_served_wire.py`를 돌린다. diff가 **assessor 역할 해시만** 바꾸는지 확인하고, `tests/domain/prompting/test_frame.py`·`tests/domain/prompting/test_served_bundle_invariants.py`·`tests/content_cli/*`의 리비전 핀을 갱신한다.

- [ ] **Step 7: 통과 확인과 커밋**

```bash
uv run pytest -q -p no:cacheprovider tests/domain/prompting tests/content_cli tests/operations
git add src/relationship_quest_chat/domain/prompting/frame.py \
  src/relationship_quest_chat/domain/prompting/split_assessment.py \
  scripts/assessor_context_mode_compare.py \
  tests/domain/prompting/test_persona_slice.py
git commit -m "feat(prompting): assessor 장면 문맥에 페르소나 조각 슬롯을 더하라"
```

---
## Task 8: 배포 조건 확인 — 큐 p95 회귀와 전체 레인

**Files:**
- Modify: `docs/deployment/chat-svc-internal-api.md`(§events·§Turn result DTO 최종 검토)
- Modify: `docs/superpowers/specs/README.md`(SDD 09 §8 상태를 Phase B 구현으로 갱신)
- Create: `outputs/parallel-assessor-load-20260915/report.md`(커밋하지 않는다)

**스펙 정정 — 프로파일 이름:** SDD 09 §12는 배포 조건을 "부하 프로파일(`normal-1000`)"이라고 적었다. `scripts/capacity/profiles.json`에 그 이름은 없고 1,000 규모는 `normal-1000-probe`(`fleet_load` 전용)와 `normal-1000-single` 둘이다. 이 계획은 단일 체크아웃에서 돌릴 수 있는 `normal-1000-single`을 기준으로 삼는다.

**Steps:**

- [ ] **Step 1: 병렬화 전 기준선을 잡는다**

Task 1 직전 커밋(`6b921ad4`)을 별도 워크트리에 체크아웃해 같은 명령을 돌리고 `assessment.completed` 이벤트의 `latencyMs`·`queue_age_seconds` p95를 기록한다.

```bash
uv run python -m scripts.capacity.run --profile normal-1000-single \
  --api-source /private/tmp/api-capacity-phase-b \
  --output /private/tmp/chat-capacity/phase-b-baseline
```

- [ ] **Step 2: 병렬화 뒤 같은 프로파일을 돌린다**

```bash
uv run python -m scripts.capacity.run --profile normal-1000-single \
  --api-source /private/tmp/api-capacity-phase-b \
  --output /private/tmp/chat-capacity/phase-b-parallel
```

- [ ] **Step 3: 두 결과를 비교하고 판정한다**

배포 조건은 "assessment 큐 p95 회귀 없음"이다. 잡이 더 일찍 생기므로 **큐 대기 시간(`queue_age_seconds`)은 오히려 늘어나는 것이 정상**이다 — 대사를 기다리던 시간이 큐 시간으로 옮겨 온 것이기 때문이다. 회귀로 판정할 지표는 둘이다: (1) `assessment.completed`의 `latencyMs` p95, (2) 턴당 admission 거절률(`assessment.backlog_rejected` 건수). 둘 다 기준선 이내여야 한다. 결과를 `outputs/parallel-assessor-load-20260915/report.md`에 남긴다.

- [ ] **Step 4: 전체 레인을 돌린다**

```bash
uv run pytest -q -p no:cacheprovider
RQC_PG_TEST_ADMIN_URL='postgresql+psycopg://dokilabs:dokilabs-local@127.0.0.1:54329/postgres' scripts/gate_postgres.sh
```

비-pg는 기준선 환경 3건 외 실패 0. pg는 기준선 4건에서 `test_head_schema_matches_metadata_and_reviewed_ddl`이 빠진 **3건 외 실패 0**이다.

- [ ] **Step 5: 문서를 닫고 커밋한다**

```bash
git add docs/deployment/chat-svc-internal-api.md docs/superpowers/specs/README.md
git commit -m "docs: 병렬 assessor와 assessment_ready 계약을 문서에 반영하라"
```

---

## 범위 밖(이 계획이 하지 않는 것)

- **캐릭터별 계수 표**(설계 §6.2), **api-svc 원장 교체**(ADR-0017의 `member_character` 3컬럼), **앱 게이지·자물쇠**. 셋 다 Phase C이며 콘텐츠 팀 확정과 api-svc ADR 승인이 선행 조건이다.
- **골든 v6.0.0 재고정**과 `settlement_rule_set_version=affinity-settlement-rules-v1`·`metric_catalog_version=affinity-metrics-v6` 문자열 반영. 이 둘은 backoffice eval-svc의 재고정 작업이며 Phase A를 닫는 일이다. Phase B의 어떤 태스크도 그 버전 문자열을 건드리지 않는다.
- **assessor 모델 교체와 few-shot 실험**(SDD §13). 병렬화로 지연이 대사 뒤에 숨으므로 이 계획은 모델을 바꾸지 않는다.
- **4축 `RelationshipEngine` 제거**. 유지한다.

## 실행 순서

```
1 ──┬── 3 ── 4 ── 5 ── 6 ── 8
    │                 ↑
2 ──┘                 │
7 ────────────────────┘(독립)
```

- **1과 2는 병렬로 갈 수 있다.** 1은 마이그레이션·`schema.py`·DDL 스냅샷만 만지고, 2는 `domain/prompting`과 `application/assessment_*`만 만진다. 파일이 겹치지 않는다.
- **3은 1과 2를 모두 기다린다.** 컬럼 없이 SQL을 쓸 수 없고, 커밋 전 입력 빌더 없이 워커 경로를 닫을 수 없다.
- **4는 3 뒤.** `enqueue_pending_dialogue_assessment`가 있어야 배선할 것이 생긴다.
- **5는 4 뒤.** 커밋 전 잡이 projection까지 실제로 도달해야 발행할 것이 생긴다.
- **6은 5 뒤.** `assessment_ready_payload`를 5가 만든다.
- **7은 2 뒤라면 언제든 병렬이다.** 만지는 파일은 `frame.py`·`split_assessment.py`·비교 스크립트뿐이고, 3~6의 저장소·애플리케이션 파일과 겹치지 않는다. 다만 6-B 분기로 가면 wire가 바뀌므로 그때는 5·6과 같은 시점에 커밋하지 않는다 — served-wire diff를 다른 변경과 섞지 않기 위해서다.
- **8은 마지막.** 병렬화 전후를 비교해야 하므로 1~6이 모두 들어간 뒤에만 의미가 있다.

**파일 범위가 겹치는 지점(같이 열지 말 것):**

| 파일 | 태스크 |
|---|---|
| `adapters/storage/postgres/repository.py` | 3·4·5 — 순차로만 간다 |
| `ports/chapter_run_repository.py` | 3·4 — 4가 `generation_job_for_client_message`만 더한다 |
| `application/run_support.py` | 4(`has_assessment_contract`)·5(`assessment_ready_payload`·`axes_at`) |
| `application/inline_generation.py` | 4(발행·고아)·6(`output_ready` payload) |
| `docs/deployment/chat-svc-internal-api.md` | 5·6·8 |

## 완료 판정

- 활성 15챕터 run에서 사용자 메시지를 보내면 대사가 커밋되기 전에 `assessment_jobs`에 `PENDING_DIALOGUE` 잡이 생기고, 워커가 그 잡을 이번 턴 캐릭터 대사 없이 평가한다.
- §8.3의 세 불변식이 각각 이름 붙은 테스트로 고정돼 있다: `test_assessment_after_dialogue_commit_applies_once`(정확히 한 번), `test_assessment_before_dialogue_commit_is_joined_on_commit`(커밋 없이는 원장에 들어가지 않는다), `test_assessment_ready_may_precede_output_ready`(순서를 가정하지 않는다). 셋 다 실제 PostgreSQL에서 돈다.
- 대사 생성이 영구 실패한 턴의 평가 결과가 남아 있고, 같은 `client_message_id` 재시도가 그것을 재사용해 provider를 다시 부르지 않는다(`test_orphaned_assessment_is_reused_on_retry`). 다른 메시지로 재시도하면 이전 결과가 버려진다(`test_orphaned_result_is_discarded_for_a_different_message`).
- `GET /v1/runs/{runId}/events`가 `assessment_ready`를 SSE id와 함께 내보내고 `Last-Event-ID` 재생에 포함된다. 그 프레임이 대사 스트림을 닫지 않는다.
- 턴 응답의 `reaction`이 채워진다. Phase A가 만들어 두고 호출 지점이 없던 `run_support.reaction`이 이제 제품 경로에서 불린다.
- 정산 barrier가 `PENDING_DIALOGUE`·`ORPHANED` 잡 때문에 멈추지 않는다(`test_finalize_barrier_excludes_pending_dialogue_jobs`).
- §8.4 실험 결과와 판정이 기록돼 있다. 조각을 넣지 않기로 했더라도 그 근거가 남아 있어야 판정이 끝난 것이다.
- `scripts/gate_postgres.sh` 전체가 기준선 3건 외 실패 0이고, 비-pg 전체가 기준선 3건 외 실패 0이다.
- `normal-1000-single`에서 `assessment.completed` p95와 admission 거절률이 병렬화 전 기준선 이내다.

## 인수인계

Phase A에서 넘어온 항목 중 Phase B의 어느 태스크 파일 범위에도 들어가지 않는 것을 여기 남긴다.

- **`adapters/llm/chat_messages.py`의 system 블록 병합이 `PAST_CHAPTER` 위치 구분자를 지운다.** Phase A Task 0 커밋 1이 OpenAI 호환 어댑터의 SYSTEM 블록을 하나로 합치면서, `modular_frames.py`가 블록 경계에 실어 보내던 `PAST_CHAPTER` 위치 구분자가 병합 과정에서 사라진다. 고치면 final 역할의 wire 해시가 움직이므로 wire를 어차피 재생성하는 발행과 함께 가는 것이 싸다. Phase B에서 wire가 바뀌는 유일한 지점은 Task 7의 6-B 분기이므로, **조각을 도입하기로 결정한 경우에만 그 발행에 묶어 처리한다.** 6-A로 끝나면 이 항목은 다음 발행까지 미결로 남는다.
- **최종 대사 writer가 처음으로 페르소나를 온전히 받는다**(설계 §10.2). 의도한 동작이지만 배포 시 관찰 대상이며, 골든 v6.0.0 재고정에서 최종 대사 품질을 함께 봐야 한다. eval-svc 작업이라 이 계획 밖이다.
- **레거시 동기 경로(`turn_intake.send_message`)에는 `generation_jobs` 행이 없어 `assessment_ready`가 발행되지 않는다.** 그 경로의 칩은 run DTO와 턴 결과 DTO로만 간다. 이 경로를 인라인 경로로 합칠지는 별도 결정이다.

## Self-Review 체크리스트 (계획 작성자용)

- [x] SDD 09 §8의 여섯 항목이 모두 태스크를 갖는다: §8.2.1→Task 2, §8.2.2→Task 1·3·4, §8.2.3→Task 3·4, §8.2.4→Task 3·4, §8.2.5→Task 5, §8.2.6→Task 3(barrier 테스트).
- [x] §8.3의 세 불변식이 각각 이름 붙은 실제 PostgreSQL 테스트를 갖는다.
- [x] §7의 `assessment_ready`(Task 5)와 턴 칩(Task 6), §8.4 실험(Task 7), §9 마이그레이션(Task 1), §12 배포 조건(Task 8)이 모두 태스크에 있다.
- [x] §11이 이름을 지정한 병렬 테스트 다섯 개가 전부 계획에 있다: `test_assessment_before_dialogue_commit_is_joined_on_commit`·`test_assessment_after_dialogue_commit_applies_once`·`test_orphaned_assessment_reused_on_retry`(이 계획에서는 `test_orphaned_assessment_is_reused_on_retry`로 적는다)·`test_finalize_barrier_excludes_pending_dialogue_jobs`·`test_assessment_ready_is_replayable`.
- [x] 마이그레이션(Task 1)이 나중 태스크보다 앞에 있고, 3~6이 그 컬럼에 의존한다.
- [x] 각 태스크가 독립적으로 시험 가능한 산출물로 끝난다. 1은 마이그레이션 + DDL 스냅샷, 2는 순수 도메인, 3은 저장소 계약, 4는 접수 배선, 5는 이벤트, 6은 DTO, 7은 실험 판정, 8은 배포 조건.
- [x] Phase C(캐릭터 계수·api-svc·앱)와 골든 v6.0.0 재고정을 포함하지 않는다.
- [x] 스펙 정정 세 건을 본문에 기록했다: 마이그레이션 번호 0015→0022, 발행 지점 `turn_intake`→`inline_generation` admission, 부하 프로파일 `normal-1000`→`normal-1000-single`. 여기에 결과 저장 방식 정정 한 건을 더한다 — §8.2.3은 "`assessment_results`에 `turn_no` 없이 `client_message_id`로 먼저 쓰라"고 적었으나 `turn_no`는 NOT NULL 기본키 일부다. 이 계획은 접수 시점에 이미 정해진 `turn_no`로 쓰고 `client_message_id` 컬럼을 함께 두어 소유권을 못 박으며, 커밋 전 적용을 막는 것은 `project_assessment_results`의 기존 커서 규칙이다.
- [x] 타입 일관성: `AssessmentJob.client_message_id: str | None`·`dialogue_committed: bool`, `StoredAssessmentResult.client_message_id: str | None`, `AssessmentPromptInput.character_dialogue: str | None`, `AssessmentFrame.persona_slice: tuple[str, ...]`, `assessment_ready_payload(snapshot, *, turn_no, assessment) -> dict[str, Any]`가 Task 3·4·5·6·7에서 같은 이름과 같은 타입으로 쓰인다.
- [x] 자리표시자 없음: 모든 단계가 실제 SQL·Python·명령을 담고 있다. 단 하나의 예외는 Task 2 Step 6의 `"PIN_THE_EXISTING_HASH_FROM_THE_FIXTURE"`이며, 그것은 변경 전 코드에서 계산해 적으라는 지시가 같은 단계에 붙어 있다.
