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


def test_lifecycle_runner_is_one_lane_without_partitions():
    settings = RuntimeSettings.from_env({"RQC_DATABASE_URL": "postgresql+psycopg://localhost/test"})
    assert settings.lifecycle_max_concurrency == 2
    assert settings.lifecycle_max_waiters is None
    assert settings.lifecycle_wait_timeout_seconds is None
    assert not hasattr(settings, "lifecycle_role_partition_enabled")
    assert not hasattr(settings, "inline_role_partition_enabled")
    settings.validate_api()


def test_lifecycle_runner_rejects_invalid_limits():
    with pytest.raises(SettingsError):
        RuntimeSettings.from_env({"RQC_LIFECYCLE_MAX_CONCURRENCY": "0"})
    with pytest.raises(SettingsError):
        RuntimeSettings.from_env({"RQC_LIFECYCLE_ROLE_PARTITION_ENABLED": "true"})
