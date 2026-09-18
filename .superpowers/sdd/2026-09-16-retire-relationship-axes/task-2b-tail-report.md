# Task 2b-tail 보고서

## 변경

0024 이전 마이그레이션 창에서 현재 `created_run` writer가 생략하는 은퇴 축 컬럼을
시험 지원 코드가 옛 writer의 값으로 채우도록 했다. 공용 헬퍼는
`tests/support/postgres.py`의 `seed_retired_axis_defaults`에 두었다. PostgreSQL 시험
지원 코드가 모이는 위치이고, migration-window 시험 네 곳이 같은 보정이 필요하기
때문이다. 헬퍼는 `runtime.chapter_run_aggregate`의 `familiarity`, `trust`, `comfort`,
`attraction`에 각각 `10`, `10`, `10`, `5`의 임시 server default를 설정한다.

호출 위치는 다음 네 곳이다.

- `tests/integration/assessment/test_admission_postgres.py`의 0010 downgrade 두 시험
- `tests/adapters/storage/test_generation_result_index_migration.py`의 0009 upgrade 시험
- `tests/adapters/storage/test_lifecycle_commands_migration.py`의 0014 upgrade 시험

각 호출은 옛 writer가 직접 기록하던 값을 현재 writer 대신 시험에서 채우는 이유를
한 줄 주석으로 설명한다. 마이그레이션과 `created_run`의 run·pin·aggregate·snapshot
생성 로직은 수정하지 않았다.

## PG 레인 수치

같은 명령을 수정 전후에 직접 실행했다.

```text
RQC_PG_TEST_ADMIN_URL='postgresql+psycopg://dokilabs:dokilabs-local@127.0.0.1:54329/postgres' \
PATH="$PWD/.venv/bin:$PATH" .venv/bin/python -m scripts.postgres_gate
```

수정 전:

```text
12 failed, 268 passed, 3553 deselected, 318 errors
```

수정 후:

```text
2 failed, 595 passed, 3553 deselected, 0 errors
```

연쇄 teardown 오류 318건과 네 migration-window 원인 실패는 사라졌다.

## 예상과 달랐던 점

기대한 결과는 `pg_dump` 부재로 인한 1 failed, 0 errors였다. 실제로
`tests/adapters/storage/test_fresh_migration_path.py::test_head_schema_matches_metadata_and_reviewed_ddl`
는 예상한 `FileNotFoundError: pg_dump`로 남았다. 추가로
`tests/integration/run_execution/test_lifecycle_commands_postgres.py::test_finalize_command_waits_for_contiguous_assessment_then_claims_and_acks`
가 `completion.result["axes"]`의 `KeyError`로 실패했다. 해당 테스트는 작업 트리에서
Task 2b 변경이 없고, 현재 Task 2b 코드가 terminal 결과에서 `axes`를 제거했지만,
지시된 네 파일 밖이므로 수정하지 않았다. 이미 Task 2b 변경이 들어간
`tests/operations/test_db_ops_role_grants_pg.py`도 편집하거나 스테이지하지 않았으며,
이번 레인에서는 실패하지 않았다.
