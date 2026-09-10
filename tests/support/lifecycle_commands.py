"""PostgreSQL lifecycle command store builders."""

from __future__ import annotations

from relationship_quest_chat.adapters.storage.postgres.lifecycle import (
    LifecycleCommand,
    LifecycleCommandKind,
    PostgresLifecycleCommandStore,
)
from relationship_quest_chat.application.chapter_runtime import ChapterRuntime
from tests.support.run_scenarios import (
    CHAPTER_UID,
    CHARACTER_UID,
    postgres_contract_repository,
)


def lifecycle_store(pg_clean) -> tuple[PostgresLifecycleCommandStore, object]:
    repository = postgres_contract_repository(pg_clean)
    inner = getattr(repository, "_inner", repository)
    store = PostgresLifecycleCommandStore(
        pg_clean, repository=inner, runtime=ChapterRuntime()
    )
    return store, repository


def finalize_command(
    operation_id: str, run_id: str = "life-run", *, user_id: str = "user_alice"
) -> LifecycleCommand:
    return LifecycleCommand(
        operation_id=operation_id,
        run_id=run_id,
        user_id=user_id,
        character_uid=CHARACTER_UID,
        chapter_uid=CHAPTER_UID,
        command_kind=LifecycleCommandKind.FINALIZE,
        client_action_id=operation_id,
    )


def close_command(operation_id: str, run_id: str = "life-run") -> LifecycleCommand:
    return LifecycleCommand(
        operation_id=operation_id,
        run_id=run_id,
        user_id="user_alice",
        character_uid=CHARACTER_UID,
        chapter_uid=CHAPTER_UID,
        command_kind=LifecycleCommandKind.CLOSE_WITHOUT_SETTLEMENT,
        client_action_id=operation_id,
    )
