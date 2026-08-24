"""Thin Admin adapter over P0 publication, verification, and release snapshots."""

from __future__ import annotations

from pathlib import Path

import sqlalchemy as sa

from relationship_quest_chat.adapters.storage.postgres.content_schema import (
    content_definitions,
    content_release_definitions,
    content_release_head,
    content_release_pointers,
    content_releases,
)
from relationship_quest_chat.content_cli.publish import (
    ContentReleaseHeadConflict,
    PublishReport,
)
from relationship_quest_chat.content_cli.publish import (
    publish as _publish_content,
)
from relationship_quest_chat.content_cli.publish import (
    verify as _verify_content,
)
from relationship_quest_chat.ports.content_publication import (
    LoadedContentTree,
    PublicationHeadConflict,
    PublicationResult,
    ReconciledRelease,
    VerificationFinding,
)


def _require_release_id(report: PublishReport) -> str:
    if report.release_id is None:
        raise RuntimeError("content publisher returned no release ID")
    return report.release_id


class PostgresContentPublicationGateway:
    def __init__(self, engine: sa.Engine) -> None:
        self._engine = engine

    def current_head(self) -> str | None:
        with self._engine.connect() as connection:
            connection.exec_driver_sql("SET TRANSACTION READ ONLY")
            return connection.execute(
                sa.select(content_release_head.c.release_id).where(
                    content_release_head.c.singleton == 1
                )
            ).scalar_one_or_none()

    def publish(self, *, data_dir: Path, expected_release_id: str) -> PublicationResult:
        try:
            report = _publish_content(
                data_dir=data_dir,
                engine=self._engine,
                expected_release_id=expected_release_id,
            )
        except ContentReleaseHeadConflict as exc:
            raise PublicationHeadConflict(
                expected_release_id=exc.expected_release_id,
                current_release_id=exc.current_release_id,
            ) from None
        return PublicationResult(release_id=_require_release_id(report))

    def verify(self, *, data_dir: Path) -> tuple[VerificationFinding, ...]:
        return tuple(
            VerificationFinding(
                kind=finding.kind,
                key=finding.key,
                reason=finding.reason,
            )
            for finding in _verify_content(data_dir=data_dir, engine=self._engine)
        )

    def reconcile_successor(
        self,
        *,
        loaded_tree: LoadedContentTree,
        expected_release_id: str,
    ) -> ReconciledRelease | None:
        expected_definitions = tuple(
            sorted(
                (definition.kind, definition.revision, definition.content_hash)
                for definition in loaded_tree.definitions
            )
        )
        expected_pointers = tuple(
            sorted(
                [(kind, key, "ACTIVE", revision) for kind, key, revision in loaded_tree.pointers]
                + [(kind, key, "RETIRED", None) for kind, key in loaded_tree.retired_pointers]
            )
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
            actual_definitions = tuple(
                tuple(row)
                for row in connection.execute(
                    sa.select(
                        content_release_definitions.c.kind,
                        content_release_definitions.c.revision,
                        content_definitions.c.content_hash,
                    )
                    .join(
                        content_definitions,
                        sa.and_(
                            content_definitions.c.kind == content_release_definitions.c.kind,
                            content_definitions.c.revision
                            == content_release_definitions.c.revision,
                        ),
                    )
                    .where(content_release_definitions.c.release_id == release_id)
                    .order_by(
                        content_release_definitions.c.kind,
                        content_release_definitions.c.revision,
                    )
                )
            )
            actual_pointers = tuple(
                tuple(row)
                for row in connection.execute(
                    sa.select(
                        content_release_pointers.c.kind,
                        content_release_pointers.c["key"],
                        content_release_pointers.c.state,
                        content_release_pointers.c.revision,
                    )
                    .where(content_release_pointers.c.release_id == release_id)
                    .order_by(
                        content_release_pointers.c.kind,
                        content_release_pointers.c["key"],
                    )
                )
            )
            if actual_definitions != expected_definitions or actual_pointers != expected_pointers:
                return None
            current = connection.execute(
                sa.select(content_release_head.c.release_id).where(
                    content_release_head.c.singleton == 1
                )
            ).scalar_one_or_none()
        return ReconciledRelease(release_id=release_id, is_current=release_id == current)


__all__ = ["PostgresContentPublicationGateway"]
