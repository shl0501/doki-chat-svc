from __future__ import annotations

from pathlib import Path

import pytest

from relationship_quest_chat.adapters.content import admin_publication
from relationship_quest_chat.adapters.content.admin_publication import (
    PostgresContentPublicationGateway,
)
from relationship_quest_chat.content_cli.loader import load_data_tree
from relationship_quest_chat.content_cli.publish import (
    ContentReleaseHeadConflict,
    PublishReport,
    publish,
)
from relationship_quest_chat.ports.content_publication import PublicationHeadConflict

DATA = Path(__file__).parents[1] / "data"


def test_publish_translates_expected_head_conflict(monkeypatch) -> None:
    def conflict(**_kwargs: object) -> None:
        raise ContentReleaseHeadConflict(
            expected_release_id="release-" + "1" * 32,
            current_release_id="release-" + "2" * 32,
        )

    monkeypatch.setattr(admin_publication, "_publish_content", conflict)

    with pytest.raises(PublicationHeadConflict) as raised:
        PostgresContentPublicationGateway(object()).publish(  # type: ignore[arg-type]
            data_dir=DATA, expected_release_id="release-" + "1" * 32
        )

    assert raised.value.current_release_id == "release-" + "2" * 32


def test_publish_uses_the_application_generation_policy_not_environment_overrides(
    monkeypatch,
) -> None:
    captured = {}

    def record(**kwargs: object) -> PublishReport:
        captured.update(kwargs)
        return PublishReport("release-" + "a" * 32, True, 1, 0, 1, 1)

    monkeypatch.setenv("RQC_DIALOGUE_MODEL_CONFIG_VERSION", "dialogue-r1")
    monkeypatch.setenv("RQC_ASSESSOR_MODEL_CONFIG_VERSION", "assessor-r1")
    monkeypatch.setenv("RQC_FINAL_DIALOGUE_MODEL_CONFIG_VERSION", "final-r1")
    monkeypatch.setenv("RQC_USER_FINAL_MODEL_CONFIG_VERSION", "user-final-r1")
    monkeypatch.setattr(admin_publication, "_publish_content", record)

    PostgresContentPublicationGateway(object()).publish(  # type: ignore[arg-type]
        data_dir=DATA, expected_release_id="release-" + "1" * 32
    )

    selection = captured["model_configs"]
    assert selection.by_role() == (
        ("dialogue", "dialogue-gemini-3-6-flash-native-minimal-v1"),
        ("assessor", "assessor-gemini-3-6-flash-low-v1"),
        ("final", "final-dialogue-gemini-3-6-flash-minimal-v1"),
        ("user_final", "dialogue-gemini-3-6-flash-minimal-v1"),
    )


@pytest.mark.pg
def test_reconcile_successor_matches_exact_aggregate_snapshot(pg_content_clean) -> None:
    first = publish(data_dir=DATA, engine=pg_content_clean, allow_placeholder_uids=True)
    from tests.test_content_publish import _alternate_selection

    second = publish(
        data_dir=DATA,
        engine=pg_content_clean,
        expected_release_id=first.release_id,
        model_configs=_alternate_selection(),
        allow_placeholder_uids=True,
    )
    monkeypatch_selection = _alternate_selection()
    gateway = PostgresContentPublicationGateway(pg_content_clean, allow_placeholder_uids=True)
    gateway._model_configs = lambda: monkeypatch_selection  # type: ignore[method-assign]

    result = gateway.reconcile_successor(
        loaded_tree=load_data_tree(DATA), expected_release_id=first.release_id
    )

    assert result is not None
    assert result.release_id == second.release_id
    assert result.is_current is True


@pytest.mark.pg
def test_reconcile_rejects_tampered_version_hash(pg_content_clean) -> None:
    first = publish(data_dir=DATA, engine=pg_content_clean, allow_placeholder_uids=True)
    import sqlalchemy as sa

    from relationship_quest_chat.adapters.storage.postgres.content_schema import (
        generation_profile_versions,
    )
    from tests.test_content_publish import _alternate_selection

    publish(
        data_dir=DATA,
        engine=pg_content_clean,
        expected_release_id=first.release_id,
        model_configs=_alternate_selection(),
        allow_placeholder_uids=True,
    )
    with pg_content_clean.begin() as conn:
        conn.execute(
            sa.update(generation_profile_versions)
            .where(
                generation_profile_versions.c.id
                == sa.select(generation_profile_versions.c.id)
                .order_by(generation_profile_versions.c.id.desc())
                .limit(1)
                .scalar_subquery()
            )
            .values(payload_hash="f" * 64)
        )
    gateway = PostgresContentPublicationGateway(pg_content_clean, allow_placeholder_uids=True)
    gateway._model_configs = _alternate_selection  # type: ignore[method-assign]

    assert (
        gateway.reconcile_successor(
            loaded_tree=load_data_tree(DATA), expected_release_id=first.release_id
        )
        is None
    )
