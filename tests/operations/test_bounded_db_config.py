import pytest

from relationship_quest_chat.config import RuntimeSettings, SettingsError


def test_worker_can_disable_overflow_while_reserving_control_and_projection():
    settings = RuntimeSettings.from_env(
        {
            "RQC_DATABASE_URL": "postgresql+psycopg://localhost/test",
            "RQC_DB_POOL_SIZE": "6",
            "RQC_DB_MAX_OVERFLOW": "0",
            "RQC_INLINE_DB_MAX_CONCURRENCY": "6",
        }
    )
    assert settings.db_max_overflow == 0
    settings.validate_worker()


@pytest.mark.parametrize("value", ["-1", "bad"])
def test_overflow_cannot_be_unbounded_or_invalid(value):
    with pytest.raises(SettingsError):
        RuntimeSettings.from_env({"RQC_DB_MAX_OVERFLOW": value})
