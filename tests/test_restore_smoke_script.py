"""Static gates for the disposable chat database restore proof."""

from pathlib import Path

SCRIPT = (
    Path(__file__).resolve().parents[1] / "scripts" / "chat_restore_smoke.sh"
).read_text(encoding="utf-8")


def test_restore_smoke_checks_the_database_is_at_alembic_head() -> None:
    assert "alembic heads" in SCRIPT
    assert "alembic_version" in SCRIPT


def test_restore_smoke_checks_the_content_release_head() -> None:
    assert "content.content_release_head" in SCRIPT
    assert "release_id" in SCRIPT


def test_restore_smoke_runs_content_verify_against_the_restored_database() -> None:
    assert "relationship-quest-content verify" in SCRIPT
    assert "RQC_CONTENT_DATABASE_URL" in SCRIPT
    assert "@postgres:5432/rqc_restore" in SCRIPT


def test_restore_smoke_counts_snapshots_for_open_runs() -> None:
    assert "open_run_snapshots=" in SCRIPT
    assert "status IN ('ACTIVE','RESOLVING')" in SCRIPT


def test_restore_smoke_rejects_unresolved_release_snapshots() -> None:
    assert "content.release_characters" in SCRIPT
    assert "content.release_chapters" in SCRIPT
    assert "unresolved" in SCRIPT


def test_restore_smoke_compares_an_ordered_sha256_snapshot_fingerprint() -> None:
    assert "hashlib.sha256" in SCRIPT
    assert "ORDER BY s.run_id" in SCRIPT
    assert "snapshot_fingerprint=" in SCRIPT
