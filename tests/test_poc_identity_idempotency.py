"""Task 5 identity and session idempotency at the application boundary."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from relationship_quest_chat.adapters.http import app as app_module
from relationship_quest_chat.application.errors import (
    BadRequest,
    PlaythroughNotFound,
    RunNotFound,
)
from relationship_quest_chat.ports.chapter_run_repository import (
    GenerationInProgress,
    IdempotencyKeyReused,
)
from tests.content_contracts import (
    ACTIVE_CH1_UID,
    ACTIVE_CH2_UID,
    ACTIVE_CHARACTER_UID,
    OTHER_ACTIVE_CH1_UID,
    OTHER_ACTIVE_CHARACTER_UID,
)
from tests.support.uid_run_store import UidRunStore
from tests.test_poc_carryover_lineage import _pass_ch1_run, _store_for_ch1_pass
from tests.test_poc_live_generation import ScriptedPipeline, ScriptedPipelineFactory


@pytest.fixture(params=["memory", pytest.param("postgres", marks=pytest.mark.pg)])
def repository(request):
    if request.param == "memory":
        from relationship_quest_chat.adapters.storage.in_memory import (
            InMemoryChapterRunRepository,
        )

        return InMemoryChapterRunRepository()
    engine = request.getfixturevalue("pg_clean")
    from tests.test_split_run_repository_contract import postgres_contract_repository

    return postgres_contract_repository(engine)


def _store(
    repository=None,
    pipeline: ScriptedPipeline | None = None,
) -> UidRunStore:
    return UidRunStore(
        pipeline_factory=ScriptedPipelineFactory(pipeline or ScriptedPipeline()),
        repository=repository,
    )


def test_same_uid_request_and_idempotency_key_reuses_the_run() -> None:
    store = _store()

    first = store.resume_or_create_session(
        ACTIVE_CHARACTER_UID,
        ACTIVE_CH1_UID,
        user_id="owner-a",
        idempotency_key="same-request",
    )
    replay = store.resume_or_create_session(
        ACTIVE_CHARACTER_UID,
        ACTIVE_CH1_UID,
        user_id="owner-a",
        idempotency_key="same-request",
    )

    assert replay["runId"] == first["runId"]
    assert replay["characterUid"] == str(ACTIVE_CHARACTER_UID)
    assert replay["chapterUid"] == str(ACTIVE_CH1_UID)


def test_abandoned_run_is_not_resumed_and_a_new_one_opens() -> None:
    """나갔다 다시 들어오면 새 통화가 열린다.

    앱은 나가기 전에 "이번 도전은 여기서 끝나고, 이어서 하려면 처음부터 다시
    도전해야 한다"고 알린다. 그 약속이 지켜지는지를 고정한다 — 예전에는 나가는
    동작이 화면만 닫아서, 다시 들어오면 열린 run 을 그대로 이어받았다.
    """
    store = _store()

    first = store.resume_or_create_session(
        ACTIVE_CHARACTER_UID,
        ACTIVE_CH1_UID,
        user_id="owner-a",
        idempotency_key="first-visit",
    )
    closed = store.abandon(first["runId"], user_id="owner-a")
    assert closed["chapter"]["status"] == "ABANDONED"

    # 같은 사람이 같은 챕터로 다시 들어온다. 새 키를 들고 오는 것이 새 도전이다.
    again = store.resume_or_create_session(
        ACTIVE_CHARACTER_UID,
        ACTIVE_CH1_UID,
        user_id="owner-a",
        idempotency_key="second-visit",
    )
    assert again["runId"] != first["runId"]
    assert again["chapter"]["status"] == "ACTIVE"


def test_abandon_is_idempotent_and_owner_scoped() -> None:
    store = _store()
    run = store.resume_or_create_session(
        ACTIVE_CHARACTER_UID,
        ACTIVE_CH1_UID,
        user_id="owner-a",
        idempotency_key="leave-twice",
    )

    # 두 번 눌러도, 앱이 재시도해도 같은 결과여야 한다.
    once = store.abandon(run["runId"], user_id="owner-a")
    twice = store.abandon(run["runId"], user_id="owner-a")
    assert once["chapter"]["status"] == twice["chapter"]["status"] == "ABANDONED"

    # 남의 통화는 존재조차 알려 주지 않는다.
    with pytest.raises(RunNotFound):
        store.abandon(run["runId"], user_id="owner-b")


def test_different_uid_material_does_not_collide() -> None:
    store = _store()

    first = store.resume_or_create_session(
        ACTIVE_CHARACTER_UID,
        ACTIVE_CH1_UID,
        user_id="owner-a",
        idempotency_key="shared-key",
    )
    other = store.resume_or_create_session(
        OTHER_ACTIVE_CHARACTER_UID,
        OTHER_ACTIVE_CH1_UID,
        user_id="owner-a",
        idempotency_key="shared-key",
    )

    assert other["runId"] != first["runId"]
    assert other["characterUid"] == str(OTHER_ACTIVE_CHARACTER_UID)
    assert other["chapterUid"] == str(OTHER_ACTIVE_CH1_UID)


def test_cached_run_remains_owner_scoped() -> None:
    store = _store()
    created = store.create(
        character_uid=ACTIVE_CHARACTER_UID,
        chapter_uid=ACTIVE_CH1_UID,
        user_id="owner-a",
    )

    with pytest.raises(RunNotFound):
        store.get(created["runId"], user_id="owner-b")


def test_persisted_run_is_hidden_from_another_user_after_restart(repository) -> None:
    store = _store(repository)
    run_id = store.create(
        character_uid=ACTIVE_CHARACTER_UID,
        chapter_uid=ACTIVE_CH1_UID,
        user_id="owner-a",
    )["runId"]

    restarted = _store(repository)
    with pytest.raises(RunNotFound):
        restarted.get(run_id, user_id="owner-b")
    assert restarted.get(run_id, user_id="owner-a")["runId"] == run_id


def test_playthrough_history_and_runs_are_owner_scoped(repository) -> None:
    store = _store(repository)
    own = store.create(
        character_uid=ACTIVE_CHARACTER_UID,
        chapter_uid=ACTIVE_CH1_UID,
        user_id="owner-a",
    )
    store.create(
        character_uid=ACTIVE_CHARACTER_UID,
        chapter_uid=ACTIVE_CH1_UID,
        user_id="owner-b",
    )

    history = store.playthrough_history(user_id="owner-a")
    assert [item["latestRunId"] for item in history["items"]] == [own["runId"]]
    playthrough_id = history["items"][0]["playthroughId"]
    assert [
        run["runId"]
        for run in store.playthrough_runs(playthrough_id, user_id="owner-a")["runs"]
    ] == [own["runId"]]
    with pytest.raises(PlaythroughNotFound):
        store.playthrough_runs(playthrough_id, user_id="owner-b")


def test_other_users_message_is_hidden_and_enqueues_nothing(repository) -> None:
    store = _store(repository)
    run_id = store.create(
        character_uid=ACTIVE_CHARACTER_UID,
        chapter_uid=ACTIVE_CH1_UID,
        user_id="owner-a",
    )["runId"]

    with pytest.raises(RunNotFound):
        store.accept_message(
            run_id,
            "남의 run에 보내는 말",
            user_id="owner-b",
            client_message_id="foreign-message",
        )

    assert repository.generation_job_for_run(run_id) is None


def test_duplicate_client_message_id_replays_one_async_job(repository) -> None:
    store = _store(repository)
    run_id = store.create(
        character_uid=ACTIVE_CHARACTER_UID,
        chapter_uid=ACTIVE_CH1_UID,
        user_id="owner-a",
    )["runId"]

    first = store.accept_message(
        run_id,
        "안녕하세요.",
        user_id="owner-a",
        client_message_id="same-message",
    )
    with pytest.raises(GenerationInProgress):
        store.accept_message(
            run_id,
            "안녕하세요.",
            user_id="owner-a",
            client_message_id="same-message",
        )
    assert repository.generation_job_for_message(
        run_id, "same-message"
    ).job_id == first["generationJobId"]
    with pytest.raises(IdempotencyKeyReused):
        store.accept_message(
            run_id,
            "다른 내용입니다.",
            user_id="owner-a",
            client_message_id="same-message",
        )


def test_async_job_idempotency_survives_store_restart(repository) -> None:
    first_store = _store(repository)
    run_id = first_store.create(
        character_uid=ACTIVE_CHARACTER_UID,
        chapter_uid=ACTIVE_CH1_UID,
        user_id="owner-a",
    )["runId"]
    first = first_store.accept_message(
        run_id,
        "재시작 전 메시지",
        user_id="owner-a",
        client_message_id="restart-message",
    )

    with pytest.raises(GenerationInProgress):
        _store(repository).accept_message(
            run_id,
            "재시작 전 메시지",
            user_id="owner-a",
            client_message_id="restart-message",
        )
    assert repository.generation_job_for_message(
        run_id, "restart-message"
    ).job_id == first["generationJobId"]


def test_duplicate_finalize_action_replays_the_exact_settlement(repository) -> None:
    store = _store(repository)
    run_id = store.create(
        character_uid=ACTIVE_CHARACTER_UID,
        chapter_uid=ACTIVE_CH1_UID,
        user_id="owner-a",
    )["runId"]

    first = store.finalize(
        run_id,
        user_id="owner-a",
        client_action_id="finalize-one",
    )
    replay = _store(repository).finalize(
        run_id,
        user_id="owner-a",
        client_action_id="finalize-two",
    )

    assert replay["settlement"] == first["settlement"]
    assert replay["chapter"]["status"] == "COMPLETED"


def test_carryover_options_and_selection_are_owner_scoped() -> None:
    store = _store_for_ch1_pass()
    passed = _pass_ch1_run(store)

    own = store.carryover_options(
        ACTIVE_CHARACTER_UID,
        ACTIVE_CH2_UID,
    )
    other = store.carryover_options(
        ACTIVE_CHARACTER_UID,
        ACTIVE_CH2_UID,
        user_id="owner-b",
    )
    assert [option["runId"] for option in own["options"]] == [passed["runId"]]
    assert other["options"] == []
    with pytest.raises(BadRequest):
        store.create(
            character_uid=ACTIVE_CHARACTER_UID,
            chapter_uid=ACTIVE_CH2_UID,
            carryover_from_run_id=passed["runId"],
            user_id="owner-b",
        )


def test_production_auth_requires_gateway_identity(monkeypatch) -> None:
    monkeypatch.setenv("RQC_ENV", "production")
    monkeypatch.delenv("RQC_AUTH_MODE", raising=False)

    response = TestClient(app_module.app).get("/v1/me/playthroughs")

    assert response.status_code == 401
    assert response.json()["detail"]["error"]["code"] == "AUTHENTICATION_REQUIRED"
