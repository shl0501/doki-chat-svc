from pathlib import Path

WORKFLOW = Path(__file__).parents[1] / ".github/workflows/backend.yml"


def test_backend_workflow_has_fast_and_postgres_jobs() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "pull_request:" in text
    assert "push:" in text and "main" in text
    assert "backend-fast:" in text
    assert "backend-postgres:" in text
    assert "scripts/gate_all.sh" in text
    assert "scripts/gate_postgres.sh" in text
    assert "postgres:17.6-alpine@sha256:" in text
    assert "RQC_PG_TEST_ADMIN_URL" in text


def test_backend_workflow_is_backend_only_and_pins_actions() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "npm " not in text
    assert "GEMINI_API_KEY" not in text
    assert "OPENAI_API_KEY" not in text
    assert "actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1" in text
    assert "astral-sh/setup-uv@c771a70e6277c0a99b617c7a806ffedaca235ff9" in text
