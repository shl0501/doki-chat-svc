"""Admin publication adapter over immutable aggregate releases."""

from __future__ import annotations

from pathlib import Path
from typing import cast

import sqlalchemy as sa

from relationship_quest_chat.adapters.storage.postgres.content_schema import (
    chapter_versions,
    character_versions,
    content_release_head,
    content_releases,
    generation_profile_versions,
    release_chapters,
    release_characters,
)
from relationship_quest_chat.config import RuntimeSettings
from relationship_quest_chat.content_cli.compiler import AggregateCompiler
from relationship_quest_chat.content_cli.loader import LoadedTree
from relationship_quest_chat.content_cli.publish import (
    ContentReleaseHeadConflict,
)
from relationship_quest_chat.content_cli.publish import (
    publish as _publish_content,
)
from relationship_quest_chat.content_cli.publish import (
    verify as _verify_content,
)
from relationship_quest_chat.domain.content.aggregates import (
    GenerationModelConfigSelection,
    canonical_hash,
)
from relationship_quest_chat.ports.content_publication import (
    LoadedContentTree,
    PublicationHeadConflict,
    PublicationResult,
    ReconciledRelease,
    VerificationFinding,
)


def _selection(settings: RuntimeSettings) -> GenerationModelConfigSelection:
    return GenerationModelConfigSelection(
        dialogue_revision=settings.dialogue_model_config_version,
        assessor_revision=settings.assessor_model_config_version,
        final_revision=settings.final_dialogue_model_config_version,
        user_final_revision=settings.user_final_model_config_version,
    )


class PostgresContentPublicationGateway:
    def __init__(self, engine: sa.Engine, *, allow_placeholder_uids: bool = False) -> None:
        self._engine = engine
        # 원장이 아직 발급하지 않은 chapterUid는 admin 승격 경로에서도 기본 거절한다 —
        # 예외는 이 어댑터를 명시적으로 그렇게 조립할 때뿐이다
        # (CLI의 --allow-placeholder-uids와 같은 뜻).
        self._allow_placeholder_uids = allow_placeholder_uids

    def _model_configs(self) -> GenerationModelConfigSelection:
        return _selection(RuntimeSettings.from_env())

    def current_head(self) -> str | None:
        with self._engine.connect() as connection:
            connection.exec_driver_sql("SET TRANSACTION READ ONLY")
            return connection.execute(
                sa.select(content_release_head.c.release_id)
            ).scalar_one_or_none()

    def publish(self, *, data_dir: Path, expected_release_id: str) -> PublicationResult:
        try:
            report = _publish_content(
                data_dir=data_dir,
                engine=self._engine,
                expected_release_id=expected_release_id,
                model_configs=self._model_configs(),
                allow_placeholder_uids=self._allow_placeholder_uids,
            )
        except ContentReleaseHeadConflict as exc:
            raise PublicationHeadConflict(
                expected_release_id=exc.expected_release_id,
                current_release_id=exc.current_release_id,
            ) from None
        return PublicationResult(release_id=report.release_id)

    def verify(self, *, data_dir: Path) -> tuple[VerificationFinding, ...]:
        return tuple(
            VerificationFinding(f.aggregate, f.owner, f.reason)
            for f in _verify_content(
                data_dir=data_dir, engine=self._engine, model_configs=self._model_configs()
            )
        )

    def reconcile_successor(
        self,
        *,
        loaded_tree: LoadedContentTree,
        expected_release_id: str,
    ) -> ReconciledRelease | None:
        compiled = AggregateCompiler(Path(".")).compile(
            cast(LoadedTree, loaded_tree), self._model_configs()
        )
        with self._engine.connect() as connection:
            connection.exec_driver_sql("SET TRANSACTION READ ONLY")
            successors = tuple(
                connection.execute(
                    sa.select(content_releases.c.id)
                    .where(content_releases.c.previous_release_id == expected_release_id)
                    .order_by(content_releases.c.id)
                    .limit(2)
                ).scalars()
            )
            if len(successors) != 1:
                return None
            release_id = successors[0]
            actual_hash = _snapshot_hash(connection, release_id)
            if actual_hash != compiled.manifest_hash:
                return None
            current = connection.execute(
                sa.select(content_release_head.c.release_id)
            ).scalar_one_or_none()
        return ReconciledRelease(release_id=release_id, is_current=release_id == current)


def _snapshot_hash(connection: sa.Connection, release_id: str) -> str:
    aggregate_rows: list[list[object]] = []
    memberships: list[list[object]] = []
    for row in connection.execute(
        sa.select(
            character_versions.c.character_uid,
            character_versions.c.revision,
            character_versions.c.payload_hash,
            release_characters.c.display_order,
        )
        .join(
            release_characters, release_characters.c.character_version_id == character_versions.c.id
        )
        .where(release_characters.c.release_id == release_id)
    ):
        aggregate_rows.append(["character", str(row.character_uid), row.revision, row.payload_hash])
        memberships.append(["character", str(row.character_uid), row.revision, row.display_order])
    for row in connection.execute(
        sa.select(
            chapter_versions.c.chapter_uid,
            chapter_versions.c.revision,
            chapter_versions.c.payload_hash,
            release_chapters.c.character_uid,
            release_chapters.c.number,
            generation_profile_versions.c.revision.label("generation_revision"),
            generation_profile_versions.c.payload_hash.label("generation_hash"),
        )
        .join(release_chapters, release_chapters.c.chapter_version_id == chapter_versions.c.id)
        .join(
            generation_profile_versions,
            generation_profile_versions.c.id == release_chapters.c.generation_profile_version_id,
        )
        .where(release_chapters.c.release_id == release_id)
    ):
        aggregate_rows.append(["chapter", str(row.chapter_uid), row.revision, row.payload_hash])
        aggregate_rows.append(
            [
                "generation_profile",
                row.generation_revision,
                row.generation_revision,
                row.generation_hash,
            ]
        )
        memberships.append(
            [
                "chapter",
                str(row.character_uid),
                str(row.chapter_uid),
                row.revision,
                row.generation_revision,
                row.number,
            ]
        )
    aggregate_rows = [list(item) for item in {tuple(row) for row in aggregate_rows}]
    return canonical_hash(
        {"aggregates": sorted(aggregate_rows), "memberships": sorted(memberships)}
    )


__all__ = ["PostgresContentPublicationGateway"]
