import pytest
import sqlalchemy as sa

pytestmark = pytest.mark.pg


def test_inline_generation_schema_is_present_at_head(pg_clean) -> None:
    inspector = sa.inspect(pg_clean)
    columns = {
        item["name"] for item in inspector.get_columns("generation_jobs", schema="runtime")
    }
    assert {"execution_mode", "last_error_code", "last_error_retryable"} <= columns
    assert "presentation_jobs" in inspector.get_table_names(schema="runtime")
    indexes = {
        item["name"] for item in inspector.get_indexes("generation_jobs", schema="runtime")
    }
    assert "idx_generation_jobs_claim" in indexes
