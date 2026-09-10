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


def test_lifecycle_and_inline_partition_flags_default_off():
    settings = RuntimeSettings.from_env({"RQC_DATABASE_URL": "postgresql+psycopg://localhost/test"})
    assert settings.lifecycle_max_concurrency == 2
    assert not settings.lifecycle_role_partition_enabled
    assert not settings.inline_role_partition_enabled
    assert settings.lifecycle_reserved_receipt == settings.lifecycle_reserved_lifecycle == 0
    assert settings.inline_reserved_renewal == 0
    settings.validate_api()


def test_partition_settings_reject_invalid_totals():
    with pytest.raises(SettingsError):
        RuntimeSettings.from_env(
            {
                "RQC_LIFECYCLE_ROLE_PARTITION_ENABLED": "true",
                "RQC_LIFECYCLE_MAX_CONCURRENCY": "2",
            }
        )
    with pytest.raises(SettingsError):
        RuntimeSettings.from_env(
            {
                "RQC_LIFECYCLE_ROLE_PARTITION_ENABLED": "true",
                "RQC_LIFECYCLE_RESERVED_RECEIPT": "2",
                "RQC_LIFECYCLE_RESERVED_LIFECYCLE": "1",
            }
        )
    with pytest.raises(SettingsError):
        RuntimeSettings.from_env({"RQC_INLINE_ROLE_PARTITION_ENABLED": "true"})
    settings = RuntimeSettings.from_env(
        {
            "RQC_DB_POOL_SIZE": "8",
            "RQC_DB_MAX_OVERFLOW": "0",
            "RQC_INLINE_DB_MAX_CONCURRENCY": "8",
            "RQC_LIFECYCLE_MAX_CONCURRENCY": "2",
            "RQC_LIFECYCLE_ROLE_PARTITION_ENABLED": "true",
            "RQC_LIFECYCLE_RESERVED_RECEIPT": "1",
            "RQC_LIFECYCLE_RESERVED_LIFECYCLE": "1",
        }
    )
    with pytest.raises(SettingsError, match="LIFECYCLE_MAX_CONCURRENCY"):
        settings.validate_api()
