"""Opt-in historical metadata probe; never runs against a non-disposable PG fixture.

백만 행 시딩은 게이트 lane의 몫이 아니다 — `capacity_probe` 마커가 양쪽 lane에서 이
파일을 deselect하고, skipif는 경로를 직접 지정한 실행을 한 번 더 막는다.
"""

import json
import os

import pytest
import sqlalchemy as sa

from tests.support.run_scenarios import created_run, postgres_contract_repository

pytestmark = [
    pytest.mark.capacity_probe,
    pytest.mark.skipif(
        os.getenv("RQC_CAPACITY_PLAN_PROBE") != "1", reason="opt-in million-row plan probe"
    ),
]


@pytest.mark.parametrize("historical", [0, 100_000, 1_000_000])
def test_capacity_reads_visit_only_active_metadata(pg_clean, historical, tmp_path):
    repo = postgres_contract_repository(pg_clean)
    created_run(repo, "plan-history")
    with pg_clean.begin() as conn:
        # Seed already-retired metadata, not live accepted work. Trigger suppression
        # is confined to this disposable fixture and restored in the same transaction.
        conn.exec_driver_sql("ALTER TABLE runtime.assessment_jobs DISABLE TRIGGER USER")
        conn.exec_driver_sql(
            "ALTER TABLE runtime.assessment_admission_credits DISABLE TRIGGER USER"
        )
        conn.execute(
            sa.text(
                "INSERT INTO runtime.assessment_jobs(run_id,turn_no,status) "
                "SELECT 'plan-history',i,'DONE' FROM generate_series(1,:n) i"
            ),
            {"n": historical},
        )
        conn.execute(
            sa.text(
                "INSERT INTO runtime.assessment_admission_credits"
                "(run_id,turn_no,user_id,reservation_id,state,accounted) "
                "SELECT 'plan-history',i,'user_alice','old:'||i,'RELEASED',true "
                "FROM generate_series(1,:n) i"
            ),
            {"n": historical},
        )
        conn.exec_driver_sql("ALTER TABLE runtime.assessment_jobs ENABLE TRIGGER USER")
        conn.exec_driver_sql("ALTER TABLE runtime.assessment_admission_credits ENABLE TRIGGER USER")
        conn.execute(
            sa.text(
                "INSERT INTO runtime.assessment_jobs(run_id,turn_no,status) VALUES "
                "('plan-history',:one,'PENDING'),('plan-history',:two,'FAILED')"
            ),
            {"one": historical + 1, "two": historical + 2},
        )
        conn.exec_driver_sql("ANALYZE runtime.assessment_jobs")
        conn.exec_driver_sql("ANALYZE runtime.assessment_admission_credits")
        conn.exec_driver_sql("ANALYZE runtime.capacity_counters")
    statements = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("SELECT"):
            statements.append((statement, parameters))

    sa.event.listen(pg_clean, "before_cursor_execute", capture)
    try:
        assert repo.pending_assessment_stats()[:2] == (1, 1)
        assert repo.pending_assessment_count("plan-history") == 2
        assert repo.assessment_admission_snapshot()["outstanding"] == 2
    finally:
        sa.event.remove(pg_clean, "before_cursor_execute", capture)
    plans = []
    with pg_clean.connect() as conn:
        for statement, parameters in statements:
            plan = conn.exec_driver_sql(
                "EXPLAIN (ANALYZE,BUFFERS,FORMAT JSON) " + statement, parameters
            ).scalar_one()[0]
            plans.append(plan)
            pending = [plan["Plan"]]
            while pending:
                node = pending.pop()
                pending.extend(node.get("Plans", []))
                if node.get("Relation Name") in {"assessment_jobs", "assessment_admission_credits"}:
                    visited = (node["Actual Rows"] + node.get("Rows Removed by Filter", 0)) * node[
                        "Actual Loops"
                    ]
                    assert visited <= 2, (historical, node)
    report = tmp_path / f"capacity-plan-{historical}.json"
    report.write_text(json.dumps(plans, indent=2))
    print(
        f"historical={historical} "
        f"max_execution_ms={max(p['Execution Time'] for p in plans)} artifact={report}"
    )
